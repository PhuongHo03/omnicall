import unittest
from types import SimpleNamespace

from backend.dtos.chat_pipeline import ChatPipelineResult
from backend.providers.guardrail_provider import GuardrailResult
from backend.services.chat_service import (
    _effective_answer_quality,
    _progress_event,
    _progress_snapshot,
    _public_metadata,
    _trace_event_provenance,
    _with_input_guardrail_trace,
)
from backend.transcript_rag.controllers.pipeline_adapter import (
    TranscriptRAGPipelineAdapter,
)
from backend.transcript_rag.dtos.contracts import TranscriptRAGResult
from backend.utils.secret_redaction import redact_secrets


class ChatServiceContractTestCase(unittest.TestCase):
    def test_progress_snapshot_replays_steps_and_updates_the_current_tool_stage(self) -> None:
        planning = _progress_snapshot(
            _progress_event("turn-1", "agent_planning"),
            [],
        )
        tools_started = _progress_snapshot(
            _progress_event(
                "turn-1",
                "agent_tools",
                details={"round": 1, "tools": ["hybrid_search"]},
            ),
            planning["progress"],
        )
        tools_updated = _progress_snapshot(
            _progress_event(
                "turn-1",
                "agent_tools",
                details={
                    "round": 1,
                    "tools": ["hybrid_search"],
                    "executedCallCount": 1,
                },
            ),
            tools_started["progress"],
        )

        self.assertEqual(
            [step["stage"] for step in tools_updated["progress"]],
            ["agent_planning", "agent_tools"],
        )
        self.assertEqual(
            tools_updated["progress"][-1]["details"]["executedCallCount"],
            1,
        )

    def test_public_metadata_exposes_only_pipeline_trace(self) -> None:
        message = SimpleNamespace(
            role="assistant",
            metadata_json={
                "evidenceState": "grounded",
                "answerOriginKind": "llm_synthesis",
                "pipelineTrace": {"version": 1, "stages": []},
                "agentFlow": {"version": 1},
                "agentRawFlow": {"version": 1},
            },
        )
        metadata = _public_metadata(message)
        self.assertIn("pipelineTrace", metadata)
        self.assertNotIn("agentFlow", metadata)
        self.assertNotIn("agentRawFlow", metadata)

    def test_credentials_are_redacted_before_persistence(self) -> None:
        redacted, found = redact_secrets("key nvapi-abcdefghijklmnopqrstuvwxyz")
        self.assertTrue(found)
        self.assertNotIn("nvapi-", redacted)

    def test_common_credential_shapes_are_redacted(self) -> None:
        samples = (
            "sk-1234567890abcdefghijklmnop",
            "nvapi-1234567890abcdefghijklmnop",
            "Bearer abcdefghijklmnopqrstuvwxyz123456",
            "password=correct-horse-battery-staple",
            "api_key: abcdefghijklmnopqrstuvwxyz",
            "eyJabcdefghijk.abcdefghijk.abcdefghijk",
        )
        for sample in samples:
            with self.subTest(sample=sample[:8]):
                redacted, found = redact_secrets(sample)
                self.assertTrue(found)
                self.assertNotEqual(redacted, sample)

    def test_transcript_adapter_returns_durable_chat_contract(self) -> None:
        transcript_result = TranscriptRAGResult(
            answer="Không đủ bằng chứng.",
            evidence_state="not_enough_evidence",
            answer_origin_kind="control",
            answer_quality="insufficient",
        )
        adapter = TranscriptRAGPipelineAdapter(
            SimpleNamespace(run=lambda **_kwargs: transcript_result)
        )

        result = adapter.run(question="Ai tham gia?")

        self.assertIsInstance(result, ChatPipelineResult)
        self.assertIsNone(result.query_graph)
        self.assertEqual(result.answer_quality, "insufficient")

    def test_error_and_blocked_results_cannot_be_marked_accepted(self) -> None:
        for state, terminal in (
            ("error", "error"),
            ("blocked", "blocked"),
            ("not_enough_evidence", "completed"),
        ):
            with self.subTest(state=state):
                self.assertEqual(
                    _effective_answer_quality(
                        "accepted",
                        evidence_state=state,
                        terminal_status=terminal,
                    ),
                    "insufficient",
                )

    def test_input_guardrail_provenance_replaces_pipeline_request_gate(self) -> None:
        result = ChatPipelineResult(
            answer="ok",
            evidence_state="direct",
            answer_origin_kind="llm_synthesis",
            pipeline_trace={
                "contract": "transcript-agent.v1",
                "stages": [
                    {
                        "stage": "request_gate",
                        "status": "succeeded",
                        "durationMs": 0,
                        "provider": None,
                        "model": None,
                        "details": {"languageMode": "auto"},
                    }
                ],
            },
        )
        guardrail = GuardrailResult(
            action="allowed",
            categories=["safe"],
            confidence=0.9,
            provider="ollama-guardrail",
            model="llama-guard3:1b",
            latency_ms=42,
        )

        updated = _with_input_guardrail_trace(result, guardrail)
        stage = updated.pipeline_trace["stages"][0]

        self.assertEqual(stage["provider"], "ollama-guardrail")
        self.assertEqual(stage["model"], "llama-guard3:1b")
        self.assertEqual(stage["durationMs"], 42)
        self.assertEqual(stage["details"]["languageMode"], "auto")
        self.assertEqual(stage["details"]["categories"], ["safe"])

    def test_trace_provenance_distinguishes_rule_guardrail_llm_and_tools(self) -> None:
        rule = _trace_event_provenance(
            {
                "stage": "request_gate",
                "provider": "rule-based",
                "model": "injection-pattern",
                "details": {},
            }
        )
        guardrail = _trace_event_provenance(
            {
                "stage": "output_policy",
                "provider": "ollama-guardrail",
                "model": "llama-guard3:1b",
                "details": {},
            }
        )
        llm = _trace_event_provenance(
            {
                "stage": "agent_review",
                "provider": "openai-compatible",
                "model": "Qwen/Qwen3.6-35B-A3B",
                "details": {"execution": {"profileId": "endpoint-primary"}},
            }
        )
        tools = _trace_event_provenance(
            {"stage": "agent_tools", "provider": None, "model": None, "details": {}}
        )

        self.assertEqual(
            (rule["executor_type"], rule["resource"], rule["model"]),
            ("rule", "injection-pattern", None),
        )
        self.assertEqual(
            (guardrail["executor_type"], guardrail["model"]),
            ("guardrail", "llama-guard3:1b"),
        )
        self.assertEqual(
            (llm["executor_type"], llm["model"]),
            ("llm", "Qwen/Qwen3.6-35B-A3B"),
        )
        self.assertEqual(tools["executor_type"], "tool")


if __name__ == "__main__":
    unittest.main()
