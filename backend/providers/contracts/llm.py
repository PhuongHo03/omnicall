"""Contracts and request configuration shared by LLM adapters."""

from dataclasses import dataclass
from typing import Any, Protocol

from backend.configs.llm_endpoint import DEFAULT_LLM_ENDPOINT_PATH


class LLMProviderError(RuntimeError):
    def __init__(self, message: str, *, retryable: bool = False, code: str = "llm_provider_error") -> None:
        super().__init__(message)
        self.retryable = retryable
        self.code = code


class LLMProvider(Protocol):
    provider_name: str
    model_name: str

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
        ...


@dataclass(frozen=True)
class LLMRequestConfig:
    base_url: str
    model: str
    endpoint_path: str = DEFAULT_LLM_ENDPOINT_PATH
    api_key: str = ""
    timeout_seconds: float = 60.0
    max_retries: int = 1
    retry_backoff_seconds: float = 0.2
    context_length: int | None = None
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class LLMProviderProfile:
    profile_id: str
    kind: str
    base_url: str
    endpoint_path: str
    model: str
    api_key_env: str
    context_capacity: int
    output_capacity: int
    request_timeout_cap_seconds: float
    max_retries: int
    retry_backoff_seconds: float
    concurrency: int
    profile_digest: str
