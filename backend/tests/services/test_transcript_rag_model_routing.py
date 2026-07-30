from __future__ import annotations

import unittest
from pathlib import Path
from threading import Semaphore

from backend.configs.settings import Settings
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.providers.llm_provider import (
    TranscriptAnswerExecutor,
    TranscriptAnswerProviderError,
    TranscriptModelCandidate,
)


class TranscriptRAGModelRoutingTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            _env_file=None,
            CIRCUIT_BREAKER_ENABLED=False,
            TRANSCRIPT_RAG_ANSWER_REPAIR_COUNT=0,
            TRANSCRIPT_RAG_ANSWER_ATTEMPT_TIMEOUT_SECONDS=10,
            TRANSCRIPT_RAG_ANSWER_STAGE_DEADLINE_SECONDS=30,
        )
        self.transcript_settings = TranscriptRAGSettings.from_app_settings(
            self.settings
        )

    def test_endpoint_is_the_only_transcript_answer_provider(self) -> None:
        calls: list[str] = []
        endpoint = _SuccessfulProvider(
            "openai-compatible",
            "endpoint-model",
            calls,
        )
        executor = TranscriptAnswerExecutor(
            _candidate("endpoint-primary", endpoint),
            settings=self.settings,
            transcript_settings=self.transcript_settings,
        )

        result = executor.generate(
            system_prompt="Use transcript evidence.",
            user_prompt='{"evidence":[]}',
            response_schema={"type": "object"},
            validator=lambda payload: (
                () if payload.get("spans") else ("spans_required",)
            ),
        )

        self.assertEqual(calls, ["openai-compatible"])
        self.assertEqual(result.profile_id, "endpoint-primary")
        self.assertEqual(result.provider, "openai-compatible")
        self.assertEqual(
            [attempt.outcome for attempt in result.attempts],
            ["success"],
        )

    def test_endpoint_failure_is_not_routed_to_another_model(self) -> None:
        calls: list[str] = []
        endpoint = _FailingProvider(
            "openai-compatible",
            "endpoint-model",
            calls,
        )
        executor = TranscriptAnswerExecutor(
            _candidate("endpoint-primary", endpoint),
            settings=self.settings,
            transcript_settings=self.transcript_settings,
        )

        with self.assertRaises(TranscriptAnswerProviderError) as raised:
            executor.generate(
                system_prompt="Use transcript evidence.",
                user_prompt='{"evidence":[]}',
                response_schema={"type": "object"},
                validator=lambda _payload: (),
            )

        self.assertEqual(calls, ["openai-compatible"])
        self.assertEqual(
            [attempt.outcome for attempt in raised.exception.attempts],
            ["provider_error"],
        )

    def test_transcript_package_has_no_external_pipeline_runtime_dependency(
        self,
    ) -> None:
        package = Path(__file__).resolve().parents[2] / "transcript_rag"
        source = "\n".join(
            path.read_text(encoding="utf-8")
            for path in package.rglob("*.py")
        )

        forbidden = ("QualityFirstModelRouter", "RoleAwareLLMExecutor")
        for dependency in forbidden:
            self.assertNotIn(dependency, source)


def _candidate(
    profile_id: str,
    provider,
) -> TranscriptModelCandidate:
    return TranscriptModelCandidate(
        profile_id=profile_id,
        provider=provider,
        provider_name=provider.provider_name,
        model_name=provider.model_name,
        timeout_cap_seconds=10,
        context_capacity=8192,
        output_capacity=2048,
        slot=Semaphore(1),
    )


class _FailingProvider:
    def __init__(
        self,
        provider_name: str,
        model_name: str,
        calls: list[str],
    ):
        self.provider_name = provider_name
        self.model_name = model_name
        self.calls = calls

    def generate_json(self, **_kwargs):
        self.calls.append(self.provider_name)
        raise RuntimeError("endpoint unavailable")


class _SuccessfulProvider:
    def __init__(
        self,
        provider_name: str,
        model_name: str,
        calls: list[str],
    ):
        self.provider_name = provider_name
        self.model_name = model_name
        self.calls = calls

    def generate_json(self, **_kwargs):
        self.calls.append(self.provider_name)
        return {
            "spans": [
                {
                    "text": "Verified transcript span.",
                    "chunkId": "chunk-1",
                }
            ]
        }


if __name__ == "__main__":
    unittest.main()
