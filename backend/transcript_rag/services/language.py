from __future__ import annotations

import re
from dataclasses import dataclass


_VIETNAMESE_MARKS = frozenset("ăâđêôơưáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệ"
                              "íìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ")
_VIETNAMESE_WORDS = frozenset(
    {
        "anh",
        "ban",
        "bạn",
        "bao",
        "bi",
        "bị",
        "buoi",
        "buổi",
        "cac",
        "các",
        "cho",
        "co",
        "có",
        "cuoc",
        "cuộc",
        "cua",
        "của",
        "da",
        "đã",
        "day",
        "đây",
        "gi",
        "gì",
        "hay",
        "khong",
        "không",
        "lam",
        "làm",
        "nao",
        "nào",
        "noi",
        "nói",
        "nhung",
        "những",
        "tai",
        "tại",
        "the",
        "thế",
        "thi",
        "thì",
        "tom",
        "tóm",
        "toi",
        "tôi",
        "trong",
        "ve",
        "về",
        "voi",
        "với",
        "xin",
    }
)
_ENGLISH_WORDS = frozenset(
    {
        "about",
        "and",
        "are",
        "can",
        "did",
        "do",
        "does",
        "for",
        "from",
        "hello",
        "help",
        "how",
        "in",
        "is",
        "call",
        "evidence",
        "meeting",
        "of",
        "participants",
        "please",
        "provided",
        "shows",
        "summarize",
        "the",
        "there",
        "this",
        "to",
        "what",
        "when",
        "who",
        "why",
        "with",
        "you",
    }
)
_LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{2,8})?$")


@dataclass(frozen=True)
class LanguageResolution:
    code: str
    source: str
    confidence: float


class TranscriptLanguageService:
    """Resolve auto language without treating the browser locale as authority."""

    def fallback(self, question: str, history) -> LanguageResolution:
        current = detect_language(question)
        if current is not None:
            return LanguageResolution(current, "current_question", 0.9)
        for item in reversed(list(history or ())[-6:]):
            content = getattr(item, "content", None)
            if not isinstance(content, str):
                continue
            inherited = detect_language(content)
            if inherited is not None:
                return LanguageResolution(inherited, "conversation_history", 0.75)
        return LanguageResolution("en", "system_fallback", 0.3)

    def normalize_model_resolution(
        self,
        *,
        code: object,
        source: object,
        confidence: object,
        fallback: LanguageResolution,
    ) -> LanguageResolution:
        normalized_code = normalize_language_code(code)
        if normalized_code is None:
            return fallback
        normalized_source = (
            source
            if source in {"current_question", "conversation_history", "system_fallback"}
            else "current_question"
        )
        normalized_confidence = (
            float(confidence)
            if isinstance(confidence, int | float)
            and not isinstance(confidence, bool)
            else fallback.confidence
        )
        return LanguageResolution(
            normalized_code,
            str(normalized_source),
            min(1.0, max(0.0, normalized_confidence)),
        )

    def matches(self, text: str, expected: str) -> bool | None:
        vi_score, en_score = _language_scores(text)
        vi_score = max(vi_score, _marked_word_count(text))
        expected_base = expected.casefold().split("-", 1)[0]
        # The two word lists share spellings ("the", "do", "to"), and an answer may
        # quote names in the other language, so compare the scores, not one count.
        if expected_base == "vi" and max(vi_score, en_score) >= 3:
            return vi_score >= en_score
        if expected_base == "en" and max(vi_score, en_score) >= 3:
            return en_score >= vi_score
        detected = detect_language(text)
        if detected is None:
            return None
        return detected == expected_base


def normalize_language_code(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().casefold().replace("_", "-")
    aliases = {
        "english": "en",
        "vietnamese": "vi",
        "tiếng anh": "en",
        "tiếng việt": "vi",
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if _LANGUAGE_CODE.fullmatch(normalized) else None


def detect_language(text: str) -> str | None:
    normalized = text.casefold()
    if any(character in _VIETNAMESE_MARKS for character in normalized):
        return "vi"
    vi_score, en_score = _language_scores(text)
    if vi_score >= 2 and vi_score > en_score:
        return "vi"
    if en_score >= 2 and en_score > vi_score:
        return "en"
    return None


def _language_scores(text: str) -> tuple[int, int]:
    normalized = text.casefold()
    words = re.findall(r"[^\W\d_]+", normalized, flags=re.UNICODE)
    if not words:
        return 0, 0
    vi_score = sum(word in _VIETNAMESE_WORDS for word in words)
    en_score = sum(word in _ENGLISH_WORDS for word in words)
    return vi_score, en_score


def _marked_word_count(text: str) -> int:
    words = re.findall(r"[^\W\d_]+", text.casefold(), flags=re.UNICODE)
    return sum(any(character in _VIETNAMESE_MARKS for character in word) for word in words)
