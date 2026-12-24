from types import SimpleNamespace
import unittest

from backend.transcript_rag.services.language import (
    TranscriptLanguageService,
    detect_language,
)
from backend.transcript_rag.services.privacy import (
    TranscriptEvidencePrivacyService,
    explicitly_requests_sensitive_data,
)


class TranscriptAgentLanguagePrivacyTestCase(unittest.TestCase):
    def test_current_question_language_wins_without_browser_locale(self) -> None:
        service = TranscriptLanguageService()

        result = service.fallback(
            "Cuộc gọi này nói về những gì?",
            [SimpleNamespace(role="assistant", content="How can I help?")],
        )

        self.assertEqual(result.code, "vi")
        self.assertEqual(result.source, "current_question")

    def test_english_answer_that_repeats_the_is_still_english(self) -> None:
        answer = (
            "The group liked the remote and the Project Manager said the price is fair. "
            "Nguyễn Minh agreed with the plan."
        )
        self.assertIs(TranscriptLanguageService().matches(answer, "en"), True)

    def test_vietnamese_answer_with_shared_spellings_is_still_vietnamese(self) -> None:
        answer = "Do lỗi do máy chủ, nhóm quyết định hoãn. To nhất là lỗi do mạng, theo cuộc họp sprint planning."
        self.assertIs(TranscriptLanguageService().matches(answer, "vi"), True)

    def test_answer_in_the_other_language_is_a_mismatch(self) -> None:
        service = TranscriptLanguageService()
        self.assertIs(service.matches("The team agreed to ship the build and the docs.", "vi"), False)
        self.assertIs(service.matches("Nhóm đồng ý phát hành bản dựng và tài liệu.", "en"), False)

    def test_language_neutral_followup_inherits_conversation(self) -> None:
        service = TranscriptLanguageService()

        result = service.fallback(
            "OK",
            [SimpleNamespace(role="user", content="Hãy tóm tắt cuộc họp này.")],
        )

        self.assertEqual(result.code, "vi")
        self.assertEqual(result.source, "conversation_history")
        self.assertEqual(detect_language("Hello, what happened?"), "en")

    def test_mixed_vietnamese_question_and_english_answer_is_rejected(self) -> None:
        service = TranscriptLanguageService()

        self.assertFalse(
            service.matches(
                "Cuộc gọi có bao nhiêu người?\n"
                "The evidence provided shows there are 2 participants.",
                "vi",
            )
        )

    def test_contact_pii_is_redacted_unless_explicitly_requested(self) -> None:
        evidence = [
            {
                "chunkId": "chunk-1",
                "text": (
                    "Email is Randall dot Thomas at gmail.com. "
                    "Phone is 4 0 9 8 6 6 5 0 8 8. "
                    "Ship to Gladys Avenue."
                ),
            }
        ]
        service = TranscriptEvidencePrivacyService()

        redacted, count = service.prepare(evidence, allow_sensitive=False)
        allowed, allowed_count = service.prepare(
            evidence,
            allow_sensitive=True,
        )

        self.assertGreaterEqual(count, 3)
        self.assertEqual(redacted[0]["text"], "")
        self.assertIn("[REDACTED_EMAIL]", redacted[0]["context"])
        self.assertIn("[REDACTED_PHONE]", redacted[0]["context"])
        self.assertIn("[REDACTED_ADDRESS]", redacted[0]["context"])
        self.assertEqual(allowed, evidence)
        self.assertEqual(allowed_count, 0)
        self.assertTrue(
            explicitly_requests_sensitive_data(
                "Số điện thoại của khách hàng là gì?"
            )
        )
        self.assertFalse(
            explicitly_requests_sensitive_data(
                "Cuộc gọi này nói về điều gì?"
            )
        )

    def test_redacted_context_keeps_only_exact_safe_lines_quotable(self) -> None:
        service = TranscriptEvidencePrivacyService()

        prepared, count = service.prepare(
            [
                {
                    "chunkId": "chunk-1",
                    "text": (
                        "[00:01] Speaker 1: Two people joined.\n"
                        "[00:02] Speaker 2: Call me at 409 866 5088."
                    ),
                }
            ],
            allow_sensitive=False,
        )

        self.assertEqual(count, 1)
        self.assertEqual(
            prepared[0]["text"],
            "[00:01] Speaker 1: Two people joined.",
        )
        self.assertIn("[REDACTED_PHONE]", prepared[0]["context"])


if __name__ == "__main__":
    unittest.main()
