import unittest
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.dtos.chat_pipeline import ChatPipelineResult
from backend.providers.guardrail_provider import GuardrailResult
from backend.services.chat_service import (
    MeetingChatService,
    _effective_answer_quality,
    _progress_event,
    _progress_snapshot,
    _public_metadata,
    _trace_event_provenance,
    _with_input_guardrail_trace,
)
from backend.tests.fakes import CollectingOperationalLogService
from backend.transcript_rag.agent.orchestrator import _model_failure_result
from backend.transcript_rag.controllers.pipeline_adapter import (
    TranscriptRAGPipelineAdapter,
)
from backend.transcript_rag.dtos.contracts import (
    TranscriptAnswerAttempt,
    TranscriptRAGResult,
)
from backend.transcript_rag.providers.llm_provider import (
    TranscriptAnswerProviderError,
)
from backend.utils.secret_redaction import redact_secrets


class ChatServiceContractTestCase(unittest.TestCase):
    def test_progress_messages_group_fast_validation_stages(self) -> None:
        review = _progress_event("turn-1", "agent_review")
        citations = _progress_event("turn-1", "citation_validation")
        output_policy = _progress_event("turn-1", "output_policy")

        self.assertEqual(review["message"], "Đang kiểm tra câu trả lời...")
        self.assertEqual(citations["message"], review["message"])
        self.assertEqual(output_policy["message"], review["message"])
        self.assertEqual(
            _progress_event("turn-1", "unknown")["message"],
            "Đang xử lý...",
        )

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

    def test_record_progress_returns_cumulative_snapshot_for_live_publish(self) -> None:
        queued = _progress_snapshot(
            _progress_event("turn-1", "queued"),
            [],
        )
        user_message = SimpleNamespace(
            id="user-message-1",
            metadata_json={"chatProgress": queued},
        )
        commits: list[str] = []
        service = MeetingChatService.__new__(MeetingChatService)
        service.chat_turns = SimpleNamespace(
            get=lambda _turn_id: SimpleNamespace(
                user_message_id=user_message.id,
            ),
        )
        service.chat_messages = SimpleNamespace(
            get_by_id=lambda _message_id: user_message,
        )
        service.session = SimpleNamespace(
            commit=lambda: commits.append("commit"),
        )

        request_gate = service.record_progress(
            turn_id="turn-1",
            event=_progress_event("turn-1", "request_gate"),
        )
        planning = service.record_progress(
            turn_id="turn-1",
            event=_progress_event("turn-1", "agent_planning"),
        )

        self.assertIsNotNone(request_gate)
        self.assertIsNotNone(planning)
        self.assertEqual(commits, ["commit", "commit"])
        self.assertEqual(
            [step["stage"] for step in request_gate["progress"]],
            ["queued", "request_gate"],
        )
        self.assertEqual(
            [step["stage"] for step in planning["progress"]],
            ["queued", "request_gate", "agent_planning"],
        )
        self.assertEqual(
            user_message.metadata_json["chatProgress"],
            planning,
        )

    def test_public_metadata_exposes_only_pipeline_trace(self) -> None:
        message = SimpleNamespace(
            role="assistant",
            metadata_json={
                "evidenceState": "grounded",
                "errorCode": "model_unavailable",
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
        self.assertNotIn("errorCode", metadata)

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

    def test_transcript_adapter_preserves_error_code(self) -> None:
        transcript_result = TranscriptRAGResult(
            answer="Model unavailable.",
            evidence_state="error",
            answer_origin_kind="control",
            terminal_status="error",
            answer_quality="insufficient",
            error_code="model_unavailable",
        )
        adapter = TranscriptRAGPipelineAdapter(
            SimpleNamespace(run=lambda **_kwargs: transcript_result)
        )

        result = adapter.run(question="Summarize")

        self.assertEqual(result.evidence_state, "error")
        self.assertEqual(result.error_code, "model_unavailable")

    def test_invalid_model_response_is_an_error_with_a_typed_code(self) -> None:
        result = _model_failure_result(
            TranscriptAnswerProviderError(
                "transcript_answer_candidates_exhausted",
                attempts=(
                    TranscriptAnswerAttempt(
                        profile_id="endpoint-primary",
                        provider="openai-responses",
                        model="test-model",
                        outcome="contract_error",
                        duration_ms=10,
                        timeout_seconds=30,
                        error_code="llm_content_invalid_json",
                        validation_errors=("llm_content_invalid_json",),
                    ),
                ),
            ),
            response_language="en",
        )

        self.assertEqual(result.evidence_state, "error")
        self.assertEqual(result.terminal_status, "error")
        self.assertEqual(result.error_code, "model_response_invalid")

    def test_terminal_model_error_is_emitted_for_admin_logs(self) -> None:
        logs = CollectingOperationalLogService()
        service = MeetingChatService.__new__(MeetingChatService)
        service.operational_logs = logs
        result = ChatPipelineResult(
            answer="The language model service is currently unavailable.",
            evidence_state="error",
            answer_origin_kind="control",
            terminal_status="error",
            answer_quality="insufficient",
            error_code="model_unavailable",
        )
        trace = {
            "contract": "transcript-agent.v1",
            "stages": [
                {
                    "stage": "agent_planning",
                    "status": "failed",
                    "details": {
                        "errorCode": "transcript_answer_failed",
                        "attempts": [
                            {
                                "outcome": "provider_error",
                                "errorCode": "llm_transport_error",
                            }
                        ],
                    },
                }
            ],
        }

        service._emit_terminal_outcome(
            SimpleNamespace(
                id="meeting-1",
                owner_user_id="user-1",
                title="Meeting",
            ),
            SimpleNamespace(id="turn-1"),
            result,
            terminal="error",
            trace=trace,
        )

        event = logs.events[0]
        self.assertEqual(event["stage"], "answer_outcome")
        self.assertEqual(event["error_type"], "model_unavailable")
        self.assertEqual(event["error_message"], result.answer)
        self.assertEqual(event["details"]["failedStage"], "agent_planning")
        self.assertEqual(
            event["details"]["attempts"][0]["errorCode"],
            "llm_transport_error",
        )

    def test_persistence_progress_precedes_write_without_fake_output_policy(self) -> None:
        timeline: list[str] = []
        metadata_at_create: dict = {}
        assistant = SimpleNamespace(
            id="assistant-1",
            role="assistant",
            content="Không đủ bằng chứng.",
            retrieved_chunk_ids=[],
            citations=[],
            metadata_json={},
            created_at=datetime.now(UTC),
        )
        service = MeetingChatService.__new__(MeetingChatService)
        service.active_lease_token = "lease-1"
        service.settings = SimpleNamespace(chat_turn_lease_seconds=300)
        service.session = SimpleNamespace(
            rollback=lambda: timeline.append("rollback"),
            flush=lambda: timeline.append("flush"),
            commit=lambda: timeline.append("commit"),
        )
        service.chat_turns = SimpleNamespace(
            refresh_lease=lambda *_args, **_kwargs: True,
            claim_for_terminal=lambda *_args, **_kwargs: SimpleNamespace(),
            mark_terminal=lambda *_args, **_kwargs: timeline.append(
                "mark_terminal"
            ),
        )

        def create_message(**kwargs):
            timeline.append("create_assistant")
            metadata_at_create.update(deepcopy(kwargs["metadata"]))
            assistant.metadata_json = kwargs["metadata"]
            return assistant

        service.chat_messages = SimpleNamespace(create=create_message)
        service.operational_logs = CollectingOperationalLogService()
        events: list[dict] = []

        def emit(event: dict) -> None:
            events.append(event)
            timeline.append(f"event:{event['type']}:{event.get('stage', '')}")

        result = ChatPipelineResult(
            answer="Không đủ bằng chứng.",
            evidence_state="not_enough_evidence",
            answer_origin_kind="control",
            answer_quality="insufficient",
            pipeline_trace={
                "contract": "transcript-agent.v1",
                "stages": [],
            },
        )

        service._persist_result(
            SimpleNamespace(id="turn-1", lease_token="lease-1"),
            SimpleNamespace(
                id="meeting-1",
                owner_user_id="user-1",
                title="Meeting",
                pending_chat_status="started",
            ),
            SimpleNamespace(id="user-message-1"),
            result,
            emit,
        )

        status_stages = [
            event.get("stage")
            for event in events
            if event["type"] == "status"
        ]
        self.assertEqual(status_stages, ["persistence"])
        self.assertLess(
            timeline.index("event:status:persistence"),
            timeline.index("create_assistant"),
        )
        self.assertLess(
            timeline.index("event:status:persistence"),
            timeline.index("commit"),
        )
        self.assertLess(
            timeline.index("commit"),
            timeline.index("event:done:"),
        )
        persisted_stages = metadata_at_create["pipelineTrace"]["stages"]
        self.assertEqual(
            [stage["stage"] for stage in persisted_stages],
            ["persistence"],
        )
        self.assertEqual(persisted_stages[0]["status"], "succeeded")
        self.assertEqual(events[-1]["type"], "done")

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
                "provider": "openai-chat-completions",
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
