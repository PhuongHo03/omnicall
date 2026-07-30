from types import SimpleNamespace
import unittest

from backend.transcript_rag.agent.orchestrator import _extractive_fallback
from backend.transcript_rag.providers.agent_provider import (
    TranscriptAgentProvider,
)
from backend.transcript_rag.services.verification import TranscriptAnswerVerifier
from backend.transcript_rag.services.verification import attach_quote_catalog


class TranscriptAgentVerificationTestCase(unittest.TestCase):
    def test_punctuation_only_quote_difference_is_reanchored_to_source(self) -> None:
        record = SimpleNamespace(
            chunk_id="chunk-1",
            text="The counselor will contact you and explain the next step.",
        )
        payload = {
            "sentences": [
                {
                    "text": "A counselor will follow up.",
                    "evidence": [
                        {
                            "chunkId": "chunk-1",
                            "quote": (
                                "The counselor will contact you, and explain "
                                "the next step."
                            ),
                        }
                    ],
                }
            ]
        }

        errors = TranscriptAnswerVerifier(
            None,
            meeting_id="meeting-1",
            owner_user_id="user-1",
        ).validate_payload(payload, {"chunk-1": record})

        self.assertEqual(errors, ())
        self.assertEqual(
            payload["sentences"][0]["evidence"][0]["quote"],
            "The counselor will contact you and explain the next step",
        )

    def test_word_change_is_not_accepted_as_verbatim_evidence(self) -> None:
        record = SimpleNamespace(
            chunk_id="chunk-1",
            text="The counselor will contact you tomorrow.",
        )
        payload = {
            "sentences": [
                {
                    "text": "A counselor will follow up.",
                    "evidence": [
                        {
                            "chunkId": "chunk-1",
                            "quote": "The counselor will contact you next week.",
                        }
                    ],
                }
            ]
        }

        errors = TranscriptAnswerVerifier(
            None,
            meeting_id="meeting-1",
            owner_user_id="user-1",
        ).validate_payload(payload, {"chunk-1": record})

        self.assertEqual(
            errors,
            ("sentence_0_evidence_0_not_verbatim",),
        )

    def test_quote_must_come_from_model_visible_safe_text(self) -> None:
        record = SimpleNamespace(
            chunk_id="chunk-1",
            text=(
                "Two people joined.\n"
                "The phone number is 409 866 5088."
            ),
        )
        payload = {
            "sentences": [
                {
                    "text": "The phone number was stated.",
                    "evidence": [
                        {
                            "chunkId": "chunk-1",
                            "quote": "The phone number is 409 866 5088.",
                        }
                    ],
                }
            ]
        }

        errors = TranscriptAnswerVerifier(
            None,
            meeting_id="meeting-1",
            owner_user_id="user-1",
        ).validate_payload(
            payload,
            {"chunk-1": record},
            {"chunk-1": "Two people joined."},
        )

        self.assertEqual(
            errors,
            ("sentence_0_evidence_0_not_verbatim",),
        )

    def test_extractive_fallback_rejects_irrelevant_raw_chunk(self) -> None:
        record = SimpleNamespace(
            chunk_id="chunk-1",
            text="[00:00] Speaker 2: Thank you for calling the flower shop.",
        )
        verifier = TranscriptAnswerVerifier(
            None,
            meeting_id="meeting-1",
            owner_user_id="user-1",
        )

        result = _extractive_fallback(
            "Cuộc gọi này có bao nhiêu người tham gia?",
            [record],
            verifier=verifier,
            quotable_text={"chunk-1": record.text},
            response_language="vi",
        )

        self.assertEqual(result.evidence_state, "not_enough_evidence")
        self.assertEqual(result.answer_quality, "insufficient")
        self.assertEqual(result.answer_origin_kind, "control")
        self.assertNotIn("Thank you for calling", result.answer)

    def test_synthesis_schema_locks_quote_ids_to_supplied_evidence(self) -> None:
        executor = _SchemaCapturingExecutor()
        provider = TranscriptAgentProvider(executor)

        provider.synthesize(
            question="Có bao nhiêu người?",
            goals=("Đếm người",),
            evidence=[
                {
                    "chunkId": "chunk-real",
                    "speakers": ["Speaker 1", "Speaker 2"],
                    "text": "Speaker 1: Hello\nSpeaker 2: Hi",
                    "quotes": [
                        {
                            "quoteId": "quote-real",
                            "text": "Speaker 1: Hello",
                        }
                    ],
                }
            ],
            language="vi",
            deadline_monotonic=None,
            validator=lambda _payload: (),
        )

        quote_schema = executor.response_schema["properties"]["sentences"][
            "items"
        ]["properties"]["evidence"]["items"]["properties"]["quoteId"]
        self.assertEqual(
            quote_schema["enum"],
            ["quote-real"],
        )

    def test_quote_id_is_hydrated_to_exact_transcript_quote(self) -> None:
        evidence = [
            {
                "chunkId": "chunk-real",
                "text": "Speaker 1: Hello\nSpeaker 2: Hi",
            }
        ]
        catalog = attach_quote_catalog(evidence)
        payload = {
            "sentences": [
                {
                    "text": "Có hai người nói.",
                    "evidence": [{"quoteId": "quote-0002"}],
                }
            ]
        }

        errors = TranscriptAnswerVerifier(
            None,
            meeting_id="meeting-1",
            owner_user_id="user-1",
        ).validate_payload(
            payload,
            {
                "chunk-real": SimpleNamespace(
                    text="Speaker 1: Hello\nSpeaker 2: Hi"
                )
            },
            quote_catalog=catalog,
        )

        self.assertEqual(errors, ())
        self.assertEqual(
            payload["sentences"][0]["evidence"][0]["chunkId"],
            "chunk-real",
        )
        self.assertEqual(
            payload["sentences"][0]["evidence"][0]["quote"],
            "Speaker 2: Hi",
        )


class _SchemaCapturingExecutor:
    def __init__(self) -> None:
        self.response_schema = {}

    def generate(self, *, response_schema, **_kwargs):
        self.response_schema = response_schema
        return SimpleNamespace(payload={})


if __name__ == "__main__":
    unittest.main()
