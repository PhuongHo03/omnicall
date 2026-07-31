"""HTTP and JSON transport helpers shared by LLM adapters."""

import json
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from backend.providers.contracts.llm import LLMProviderError


def post_json(*, base_url: str, path: str, payload: dict[str, Any], timeout_seconds: float, max_retries: int, retry_backoff_seconds: float, api_key: str = "") -> dict[str, Any]:
    url = urljoin(ensure_trailing_slash(base_url), path)
    request = Request(url, data=json.dumps(payload).encode("utf-8"), headers=_headers(api_key), method="POST")
    attempts = max(1, max_retries + 1)
    deadline = time.monotonic() + max(0.001, timeout_seconds)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise LLMProviderError(
                "LLM provider attempt deadline exhausted.",
                retryable=True,
                code="llm_attempt_deadline_exhausted",
            ) from last_error
        try:
            with urlopen(request, timeout=remaining) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            retryable = exc.code >= 500 or exc.code == 429
            last_error = exc
            if not retryable or attempt >= attempts:
                raise LLMProviderError(
                    f"LLM provider request failed: HTTP {exc.code}",
                    retryable=retryable,
                    code=f"llm_http_{exc.code}",
                ) from exc
        except (URLError, TimeoutError) as exc:
            last_error = exc
            if attempt >= attempts:
                raise LLMProviderError(
                    f"LLM provider request failed: {exc}",
                    retryable=True,
                    code="llm_transport_error",
                ) from exc
        except json.JSONDecodeError as exc:
            raise LLMProviderError(
                "LLM provider response was not valid JSON.",
                retryable=False,
                code="llm_response_invalid_json",
            ) from exc
        backoff = retry_backoff_seconds * attempt
        remaining = deadline - time.monotonic()
        if backoff >= remaining:
            raise LLMProviderError(
                "LLM provider attempt deadline exhausted before retry.",
                retryable=True,
                code="llm_attempt_deadline_exhausted",
            ) from last_error
        time.sleep(backoff)
    raise LLMProviderError(
        f"LLM provider request failed: {last_error}",
        retryable=True,
        code="llm_transport_error",
    )


def parse_json_content(content: str) -> dict[str, Any]:
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise LLMProviderError(
            "LLM provider response was not valid JSON.",
            retryable=False,
            code="llm_content_invalid_json",
        ) from exc
    if not isinstance(parsed, dict):
        raise LLMProviderError(
            "LLM provider response JSON must be an object.",
            retryable=False,
            code="llm_content_not_object",
        )
    return parsed


def parse_json_object_from_text(content: str) -> dict[str, Any]:
    """Recover the last complete JSON object from a text-mode model response."""
    try:
        return parse_json_content(content)
    except LLMProviderError as exc:
        if exc.code != "llm_content_invalid_json":
            raise
        invalid_json_error = exc

    decoder = json.JSONDecoder()
    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for start, character in enumerate(content):
        if character != "{":
            continue
        try:
            parsed, relative_end = decoder.raw_decode(content[start:])
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            candidates.append((start + relative_end, start, parsed))
    if not candidates:
        raise invalid_json_error

    # Prefer the object ending latest in the response. When an outer and nested
    # object share that end position, prefer the outer object.
    _end, _start, parsed = max(
        candidates,
        key=lambda candidate: (candidate[0], -candidate[1]),
    )
    return parsed


def ensure_trailing_slash(value: str) -> str:
    return value if value.endswith("/") else f"{value}/"


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers
