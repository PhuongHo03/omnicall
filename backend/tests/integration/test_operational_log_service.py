import unittest

from backend.configs.settings import Settings
from backend.services.operational_log_service import OperationalLogService


class FakeOperationalLogProvider:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.clear_calls = 0

    def append(self, event: dict) -> str:
        event_id = f"{len(self.events) + 1}-0"
        self.events.insert(0, {"id": event_id, **event})
        return event_id

    def tail(self, limit: int) -> list[dict]:
        return self.events[:limit]

    def clear(self) -> int:
        self.clear_calls += 1
        had_events = bool(self.events)
        self.events.clear()
        return int(had_events)

    def delete_events(self, event_ids: list[str]) -> int:
        event_ids_set = set(event_ids)
        before = len(self.events)
        self.events = [event for event in self.events if event["id"] not in event_ids_set]
        return before - len(self.events)


class OperationalLogServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.provider = FakeOperationalLogProvider()
        self.service = OperationalLogService(
            provider=self.provider,
            settings=Settings(OPERATIONAL_LOG_MAX_LENGTH=1000),
        )

    def test_emit_tail_filter_and_clear(self) -> None:
        self.service.emit(
            level="info",
            flow="processing",
            stage="asr",
            status="succeeded",
            message="ASR completed.",
            meeting_name="Session A",
            file={"name": "meeting.mp3"},
            provider="local-asr",
            model="whisper-medium",
        )
        self.service.emit(
            level="error",
            flow="rag",
            stage="rerank",
            status="failed",
            message="Rerank failed.",
            meeting_name="Session B",
            provider="local-rerank",
            model="bge-reranker",
        )

        processing = self.service.tail(limit=100, flow="processing")
        errors = self.service.tail(limit=100, level="error")
        searched = self.service.tail(limit=100, search="meeting.mp3")

        self.assertEqual([event["stage"] for event in processing], ["asr"])
        self.assertEqual([event["stage"] for event in errors], ["rerank"])
        self.assertEqual([event["meetingName"] for event in searched], ["Session A"])
        self.assertEqual(self.service.clear(), 1)
        self.assertEqual(self.service.tail(limit=100), [])

    def test_emit_redacts_secrets_but_keeps_operational_counts(self) -> None:
        self.service.emit(
            level="info",
            flow="rag",
            stage="answer_llm",
            status="succeeded",
            message="Answer generated.",
            details={
                "apiKey": "secret-value",
                "systemPrompt": "hidden prompt",
                "tokenCount": 123,
                "questionPreview": "What was decided?",
            },
        )

        event = self.service.tail(limit=1)[0]
        self.assertEqual(event["details"]["apiKey"], "[redacted]")
        self.assertEqual(event["details"]["systemPrompt"], "[redacted]")
        self.assertEqual(event["details"]["tokenCount"], 123)
        self.assertEqual(event["details"]["questionPreview"], "What was decided?")

    def test_unknown_levels_are_not_written(self) -> None:
        self.service.emit(
            level="debug",
            flow="processing",
            stage="asr",
            status="started",
            message="Ignored.",
        )

        self.assertEqual(self.provider.events, [])

    def test_warning_level_is_retained_and_filterable(self) -> None:
        self.service.emit(
            level="warning",
            flow="rag",
            stage="request_gate",
            status="blocked",
            message="Input policy blocked the request.",
            provider="rule-based",
            model="injection-pattern",
        )

        warnings = self.service.tail(limit=100, level="warning")

        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["executorType"], "rule")
        self.assertEqual(warnings[0]["resource"], "injection-pattern")
        self.assertIsNone(warnings[0]["model"])

    def test_vector_and_rule_resources_are_not_reported_as_models(self) -> None:
        self.service.emit(
            level="info",
            flow="processing",
            stage="vector_upsert",
            status="succeeded",
            message="Vector index updated.",
            provider="milvus-rest",
            model="meeting_transcript_chunks",
        )
        vector = self.service.tail(limit=1)[0]
        self.assertEqual(vector["executorType"], "vector_store")
        self.assertEqual(vector["resource"], "meeting_transcript_chunks")
        self.assertIsNone(vector["model"])

        self.service.emit(
            level="info",
            flow="rag",
            stage="input_guardrail",
            status="succeeded",
            message="Input guardrail completed.",
            provider="rule-based",
            model="text-length",
        )
        rule = self.service.tail(limit=1)[0]
        self.assertEqual(rule["executorType"], "rule")
        self.assertEqual(rule["resource"], "text-length")
        self.assertIsNone(rule["model"])

    def test_cache_event_keeps_origin_answer_provenance(self) -> None:
        self.service.emit(
            level="info",
            flow="rag",
            stage="answer_cache",
            status="hit",
            message="Cached answer served.",
            provider="redis",
            executor_type="cache",
            resource="exact-answer-cache",
            origin_provider="openai-chat-completions",
            origin_model="answer-model",
        )
        event = self.service.tail(limit=1)[0]
        self.assertEqual(event["effectiveProvider"], "redis")
        self.assertEqual(event["originProvider"], "openai-chat-completions")
        self.assertEqual(event["originModel"], "answer-model")

    def test_agent_model_stages_keep_models_out_of_version(self) -> None:
        self.service.emit(
            level="info",
            flow="rag",
            stage="agent_synthesis",
            status="succeeded",
            message="Answer synthesized.",
            provider="openai-chat-completions",
            model="Qwen/Qwen3.6-35B-A3B",
            executor_type="pipeline",
        )
        event = self.service.tail(limit=1)[0]

        self.assertEqual(event["executorType"], "llm")
        self.assertEqual(event["effectiveProvider"], "openai-chat-completions")
        self.assertEqual(event["effectiveModel"], "Qwen/Qwen3.6-35B-A3B")
        self.assertIsNone(event["version"])

    def test_retained_pipeline_event_repairs_model_from_legacy_version(self) -> None:
        self.provider.events.insert(
            0,
            {
                "id": "legacy-1",
                "timestamp": "2026-07-30T00:00:00+00:00",
                "level": "info",
                "flow": "rag",
                "stage": "output_policy",
                "status": "succeeded",
                "message": "Output policy succeeded.",
                "provider": "ollama-guardrail",
                "model": None,
                "executorType": "pipeline",
                "version": "llama-guard3:1b",
            },
        )

        event = self.service.tail(limit=1)[0]

        self.assertEqual(event["executorType"], "guardrail")
        self.assertEqual(event["model"], "llama-guard3:1b")
        self.assertIsNone(event["version"])

    def test_nested_tool_provenance_is_not_depth_truncated(self) -> None:
        self.service.emit(
            level="info",
            flow="rag",
            stage="agent_tools",
            status="succeeded",
            message="Tools completed.",
            executor_type="tool",
            details={
                "executions": [
                    {
                        "tool": "hybrid_search",
                        "details": {
                            "rerank": {
                                "provider": "local-model-rerank",
                                "model": "bge-reranker-v2-m3",
                            }
                        },
                    }
                ]
            },
        )

        event = self.service.tail(limit=1)[0]
        rerank = event["details"]["executions"][0]["details"]["rerank"]

        self.assertEqual(rerank["provider"], "local-model-rerank")
        self.assertEqual(rerank["model"], "bge-reranker-v2-m3")

    def test_clear_by_meeting_removes_only_matching_events(self) -> None:
        for meeting_id in ("meeting-a", "meeting-b"):
            self.service.emit(
                level="info",
                flow="processing",
                stage="file",
                status="succeeded",
                message="Uploaded.",
                meeting_id=meeting_id,
            )

        self.assertEqual(self.service.clear_by_meeting("meeting-a"), 1)
        self.assertEqual([event["meetingId"] for event in self.service.tail(limit=100)], ["meeting-b"])


if __name__ == "__main__":
    unittest.main()
