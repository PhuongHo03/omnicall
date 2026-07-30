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
    post_json,
)
class OpenAICompatibleLLMProvider:
    provider_name = "openai-compatible"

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
        if (
            getattr(self.config, "reasoning_mode", "disabled") == "disabled"
            and getattr(self.config, "supports_reasoning_control", False)
        ):
            # vLLM/Qwen-compatible way to disable hidden thinking so the JSON
            # answer is emitted in message.content within the output budget.
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if max_output_tokens is not None:
            payload["max_tokens"] = max(1, max_output_tokens)
        request_started = time.monotonic()
        try:
            response = self._post_json(
                "chat/completions",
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
                "chat/completions",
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


class CustomJSONEndpointLLMProvider:
    provider_name = "custom-json-endpoint"

    def __init__(self, config: LLMRequestConfig) -> None:
        self.config = config
        self.model_name = config.model
        self.last_provider_name = self.provider_name
        self.last_provider_model = self.model_name

    def generate_json(self, *, system_prompt: str, user_prompt: str, temperature: float = 0, timeout_seconds: float | None = None, max_output_tokens: int | None = None, response_schema: dict[str, Any] | None = None) -> dict[str, Any]:
        clean_schema = _provider_schema(response_schema)
        response = post_json(
            base_url=self.config.base_url,
            path="generate-json",
            payload={
                "model": self.config.model,
                "systemPrompt": system_prompt,
                "userPrompt": user_prompt,
                "responseFormat": "json",
                **({"responseSchema": clean_schema} if clean_schema is not None else {}),
                "temperature": temperature,
                **({"maxOutputTokens": max(1, max_output_tokens)} if max_output_tokens is not None else {}),
            },
            api_key=self.config.api_key,
            timeout_seconds=min(self.config.timeout_seconds, timeout_seconds) if timeout_seconds is not None else self.config.timeout_seconds,
            max_retries=getattr(self.config, "max_retries", 1),
            retry_backoff_seconds=getattr(self.config, "retry_backoff_seconds", 0.2),
        )
        if isinstance(response.get("json"), dict):
            return response["json"]
        if isinstance(response.get("content"), str):
            return parse_json_content(response["content"])
        if isinstance(response.get("result"), dict):
            return response["result"]
        raise LLMProviderError("Custom JSON endpoint response did not include a JSON result.")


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
