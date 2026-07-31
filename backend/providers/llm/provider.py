import json
import time
from typing import Any
from backend.configs.settings import Settings
from backend.providers.contracts.llm import (
    LLMProvider,
    LLMProviderError,
    LLMRequestConfig,
)
from backend.providers.llm.transport import (
    parse_json_content,
    parse_json_object_from_text,
    post_json,
)

class OpenAIChatCompletionsLLMProvider:
    provider_name = "openai-chat-completions"

    def __init__(self, config: LLMRequestConfig) -> None:
        self.config = config
        self.model_name = config.model
        self.last_provider_name = self.provider_name
        self.last_provider_model = self.model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str, temperature: float = 0, timeout_seconds: float | None = None, max_output_tokens: int | None = None, response_schema: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_schema = _provider_schema(response_schema)
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": (
                {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "omnicall_response",
                        "strict": True,
                        "schema": clean_schema,
                    },
                }
                if clean_schema is not None
                else {"type": "json_object"}
            ),
            "temperature": temperature,
        }
        if max_output_tokens is not None:
            payload["max_tokens"] = max(1, max_output_tokens)
        request_started = time.monotonic()
        try:
            response = self._post_json(
                self.config.endpoint_path,
                payload,
                timeout_seconds=timeout_seconds,
            )
            self.last_schema_mode = (
                "json_schema" if clean_schema is not None else "json_object"
            )
        except LLMProviderError as exc:
            if clean_schema is None or exc.code not in {
                "llm_http_400",
                "llm_http_404",
                "llm_http_422",
            }:
                raise
            # Some OpenAI-compatible servers implement JSON object mode but not
            # JSON Schema. Retry once with the interoperable contract; the
            # Transcript executor still applies deterministic validation.
            payload["response_format"] = {"type": "json_object"}
            fallback_timeout = timeout_seconds
            if timeout_seconds is not None:
                fallback_timeout = timeout_seconds - (
                    time.monotonic() - request_started
                )
                if fallback_timeout <= 0:
                    raise LLMProviderError(
                        "Structured-output fallback exhausted its deadline.",
                        retryable=True,
                        code="llm_attempt_deadline_exhausted",
                    ) from exc
            response = self._post_json(
                self.config.endpoint_path,
                payload,
                timeout_seconds=fallback_timeout,
            )
            self.last_schema_mode = "json_object_fallback"
        choice = response.get("choices", [{}])[0]
        self.last_finish_reason = str(choice.get("finish_reason") or "unknown")
        content = choice.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            finish_reason = self.last_finish_reason
            code = "llm_output_exhausted" if finish_reason == "length" else "llm_empty_content"
            raise LLMProviderError(
                f"OpenAI-compatible response did not include message content (finish_reason={finish_reason}).",
                retryable=finish_reason == "length",
                code=code,
            )
        return parse_json_content(content)

    def _post_json(self, path: str, payload: dict[str, Any], *, timeout_seconds: float | None = None) -> dict[str, Any]:
        return post_json(
            base_url=self.config.base_url,
            path=path,
            payload=payload,
            api_key=self.config.api_key,
            timeout_seconds=min(self.config.timeout_seconds, timeout_seconds) if timeout_seconds is not None else self.config.timeout_seconds,
            max_retries=getattr(self.config, "max_retries", 1),
            retry_backoff_seconds=getattr(self.config, "retry_backoff_seconds", 0.2),
        )


class OpenAIResponsesLLMProvider:
    provider_name = "openai-responses"

    def __init__(self, config: LLMRequestConfig) -> None:
        self.config = config
        self.model_name = config.model
        self.last_provider_name = self.provider_name
        self.last_provider_model = self.model_name

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0,
        timeout_seconds: float | None = None,
        max_output_tokens: int | None = None,
        response_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_schema = _provider_schema(response_schema)
        response_format = (
            {
                "type": "json_schema",
                "name": "omnicall_response",
                "strict": True,
                "schema": clean_schema,
            }
            if clean_schema is not None
            else {"type": "json_object"}
        )
        payload = {
            "model": self.config.model,
            "instructions": system_prompt,
            "input": user_prompt,
            "store": False,
            "temperature": temperature,
            "text": {"format": response_format},
        }
        if max_output_tokens is not None:
            payload["max_output_tokens"] = max(1, max_output_tokens)
        request_started = time.monotonic()
        try:
            response = self._post_json(payload, timeout_seconds=timeout_seconds)
            self.last_schema_mode = (
                "json_schema" if clean_schema is not None else "json_object"
            )
        except LLMProviderError as exc:
            if clean_schema is None or exc.code not in {
                "llm_http_400",
                "llm_http_404",
                "llm_http_422",
            }:
                raise
            # Responses servers may implement JSON object mode before full
            # JSON Schema support. Retain deterministic validation in the
            # Transcript executor when this compatibility fallback is needed.
            payload["text"] = {"format": {"type": "json_object"}}
            fallback_timeout = timeout_seconds
            if timeout_seconds is not None:
                fallback_timeout = timeout_seconds - (
                    time.monotonic() - request_started
                )
                if fallback_timeout <= 0:
                    raise LLMProviderError(
                        "Structured-output fallback exhausted its deadline.",
                        retryable=True,
                        code="llm_attempt_deadline_exhausted",
                    ) from exc
            response = self._post_json(
                payload,
                timeout_seconds=fallback_timeout,
            )
            self.last_schema_mode = "json_object_fallback"
        status = str(response.get("status") or "unknown")
        incomplete_details = response.get("incomplete_details")
        self.last_finish_reason = (
            str(incomplete_details.get("reason") or status)
            if isinstance(incomplete_details, dict)
            else status
        )
        if incomplete_details is not None or status == "incomplete":
            raise LLMProviderError(
                "Responses API output was incomplete.",
                retryable=True,
                code="llm_output_exhausted",
            )
        if status in {"failed", "cancelled"}:
            raise LLMProviderError(
                f"Responses API request ended with status={status}.",
                retryable=status == "failed",
                code="llm_response_failed",
            )
        output = response.get("output")
        if not isinstance(output, list):
            output = []
        text_parts: list[str] = []
        for item in output:
            if not isinstance(item, dict) or item.get("type") != "message":
                continue
            content = item.get("content")
            if not isinstance(content, list):
                continue
            text_parts.extend(
                part["text"]
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "output_text"
                and isinstance(part.get("text"), str)
                and part["text"].strip()
            )
        content = "".join(text_parts).strip()
        if not content:
            raise LLMProviderError(
                f"Responses API did not include usable output (status={status}).",
                retryable=False,
                code="llm_empty_content",
            )
        try:
            return parse_json_content(content)
        except LLMProviderError as exc:
            if exc.code != "llm_content_invalid_json":
                raise
            # Some NIM/vLLM Responses implementations accept text.format but
            # silently execute text mode and expose Qwen reasoning before the
            # final JSON object. Recover only a complete object; the Transcript
            # executor still validates it against the requested schema.
            result = parse_json_object_from_text(content)
            self.last_schema_mode = f"{self.last_schema_mode}_text_recovery"
            return result

    def _post_json(
        self,
        payload: dict[str, Any],
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        return post_json(
            base_url=self.config.base_url,
            path=self.config.endpoint_path,
            payload=payload,
            api_key=self.config.api_key,
            timeout_seconds=(
                min(self.config.timeout_seconds, timeout_seconds)
                if timeout_seconds is not None
                else self.config.timeout_seconds
            ),
            max_retries=getattr(self.config, "max_retries", 1),
            retry_backoff_seconds=getattr(
                self.config,
                "retry_backoff_seconds",
                0.2,
            ),
        )


def _provider_schema(
    response_schema: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return an isolated JSON Schema for endpoint transports."""
    if response_schema is None:
        return None
    return dict(response_schema)


def build_llm_provider(settings: Settings, *, profile_id: str | None = None) -> LLMProvider:
    """Build the configured endpoint provider."""
    from backend.providers.llm.registry import LLMProviderRegistry

    registry = LLMProviderRegistry.from_settings(settings)
    selected = profile_id or registry.priority[0]
    if selected not in registry.profiles:
        raise LLMProviderError(f"Unknown LLM provider profile: {selected}")
    return registry.provider(selected)
