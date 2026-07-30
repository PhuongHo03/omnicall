from __future__ import annotations

import re
from copy import deepcopy


_EMAIL = re.compile(
    r"\b[A-Z0-9._%+-]+\s*(?:@|\bat\b)\s*[A-Z0-9.-]+\.[A-Z]{2,}\b",
    re.IGNORECASE,
)
_SPOKEN_EMAIL = re.compile(
    r"\b[\w'-]+(?:\s+dot\s+[\w'-]+)*\s+at\s+[\w'-]+"
    r"(?:\s+dot\s+|\.)[a-z]{2,}\b",
    re.IGNORECASE,
)
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\s().-]*){7,15}(?!\w)")
_STREET_ADDRESS = re.compile(
    r"\b\d{1,6}\s+(?:[\w'-]+\s+){0,5}"
    r"(?:street|st|avenue|ave|road|rd|boulevard|blvd|lane|ln|"
    r"drive|dr|đường|phố)\b(?:[\w\s,.-]{0,80})",
    re.IGNORECASE,
)
_STREET_NAME = re.compile(
    r"\b(?:[\w'-]+\s+){1,5}"
    r"(?:street|avenue|road|boulevard|lane|drive|đường|phố)\b",
    re.IGNORECASE,
)
_SENSITIVE_REQUEST = re.compile(
    r"\b(?:email|e-mail|phone|telephone|mobile|address|contact|"
    r"số\s+điện\s+thoại|điện\s+thoại|địa\s+chỉ|thư\s+điện\s+tử|"
    r"liên\s+hệ)\b",
    re.IGNORECASE,
)


class TranscriptEvidencePrivacyService:
    """Minimize common contact PII before evidence leaves the backend."""

    def prepare(
        self,
        evidence: list[dict],
        *,
        allow_sensitive: bool,
    ) -> tuple[list[dict], int]:
        output = deepcopy(evidence)
        if allow_sensitive:
            return output, 0
        redaction_count = 0
        for item in output:
            original_text = item.get("text")
            if not isinstance(original_text, str):
                continue
            text, count = _redact_all(original_text)
            redaction_count += count
            if count:
                # The model may use redacted context for comprehension, but it
                # can quote only unchanged source lines. This keeps outbound
                # PII minimization and exact transcript citation validation on
                # the same representation.
                item["context"] = text
                item["text"] = "\n".join(
                    line
                    for line in original_text.splitlines()
                    if line.strip() and _redact_all(line)[1] == 0
                )
        return output, redaction_count


def _redact(text: str, pattern: re.Pattern, replacement: str) -> tuple[str, int]:
    return pattern.subn(replacement, text)


def _redact_all(text: str) -> tuple[str, int]:
    count_total = 0
    for pattern, replacement in (
        (_EMAIL, "[REDACTED_EMAIL]"),
        (_SPOKEN_EMAIL, "[REDACTED_EMAIL]"),
        (_PHONE, "[REDACTED_PHONE]"),
        (_STREET_NAME, "[REDACTED_ADDRESS]"),
        (_STREET_ADDRESS, "[REDACTED_ADDRESS]"),
    ):
        text, count = _redact(text, pattern, replacement)
        count_total += count
    return text, count_total


def explicitly_requests_sensitive_data(question: str) -> bool:
    return bool(_SENSITIVE_REQUEST.search(question))
