"""Validated provider-profile registry and adapter construction."""

from __future__ import annotations

import hashlib
import json
from threading import Semaphore

from backend.providers.contracts.llm import LLMProviderProfile, LLMRequestConfig
from backend.providers.llm.provider import (
    CustomJSONEndpointLLMProvider,
    OpenAICompatibleLLMProvider,
)


class LLMRegistryConfigError(ValueError):
    pass


def parse_provider_profiles(
    raw_profiles: str | list[dict],
    raw_priority: str | list[str] | tuple[str, ...],
) -> tuple[tuple[LLMProviderProfile, ...], tuple[str, ...]]:
    if isinstance(raw_profiles, str):
        try:
            raw_profiles = json.loads(raw_profiles)
        except json.JSONDecodeError as exc:
            raise LLMRegistryConfigError("provider profiles must be valid JSON") from exc
    if not isinstance(raw_profiles, list) or not raw_profiles:
        raise LLMRegistryConfigError("provider profiles must be a non-empty array")
    priority = tuple(
        item.strip() for item in (
            raw_priority.split(",") if isinstance(raw_priority, str) else raw_priority
        ) if item.strip()
    )
    output: list[LLMProviderProfile] = []
    ids: set[str] = set()
    for item in raw_profiles:
        if not isinstance(item, dict):
            raise LLMRegistryConfigError("provider profile must be an object")
        profile_id = str(item.get("id") or "").strip()
        if not profile_id or profile_id in ids:
            raise LLMRegistryConfigError(f"provider profile ID is missing or duplicated: {profile_id}")
        ids.add(profile_id)
        kind = str(item.get("kind") or "").strip().lower()
        compatibility = str(item.get("compatibility") or "openai").strip().lower()
        normalized = {
            "profile_id": profile_id,
            "kind": kind,
            "base_url": str(item.get("baseUrl") or "").rstrip("/"),
            "model": str(item.get("model") or "").strip(),
            "compatibility": compatibility,
            # Credential values never enter the profile or its digest. The
            # environment reference is retained for runtime lookup and audit.
            "api_key_env": str(item.get("apiKeyEnv") or "").strip(),
            "context_capacity": int(item.get("contextCapacity") or 0),
            "output_capacity": int(item.get("outputCapacity") or 0),
            "request_timeout_cap_seconds": float(item.get("requestTimeoutCapSeconds") or 0),
            "max_retries": int(item.get("maxRetries") or 0),
            "retry_backoff_seconds": float(item.get("retryBackoffSeconds") or 0),
            "concurrency": int(item.get("concurrency") or 0),
            "supports_reasoning_control": bool(item.get("supportsReasoningControl", False)),
        }
        if kind != "endpoint":
            raise LLMRegistryConfigError(f"unsupported provider kind:{kind}")
        if not normalized["base_url"] or not normalized["model"]:
            raise LLMRegistryConfigError(f"profile {profile_id} requires baseUrl and model")
        for key in ("context_capacity", "output_capacity", "request_timeout_cap_seconds", "concurrency"):
            if normalized[key] <= 0:
                raise LLMRegistryConfigError(f"profile {profile_id} requires positive {key}")
        if normalized["max_retries"] < 0 or normalized["retry_backoff_seconds"] < 0:
            raise LLMRegistryConfigError(f"profile {profile_id} has invalid retry settings")
        digest = hashlib.sha256(
            json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        output.append(LLMProviderProfile(**normalized, profile_digest=digest))
    if set(priority) != ids or len(priority) != len(ids):
        raise LLMRegistryConfigError(
            "provider priority must reference every profile exactly once"
        )
    return tuple(output), priority


class LLMProviderRegistry:
    def __init__(
        self,
        profiles: tuple[LLMProviderProfile, ...],
        priority: tuple[str, ...],
        credentials: dict[str, str] | None = None,
    ) -> None:
        self.profiles = {item.profile_id: item for item in profiles}
        self.priority = priority
        self._credentials = credentials or {}
        self._providers = {item.profile_id: self._build(item) for item in profiles}
        self._slots = {item.profile_id: Semaphore(item.concurrency) for item in profiles}

    @classmethod
    def from_settings(cls, settings) -> "LLMProviderRegistry":
        profiles, priority = parse_provider_profiles(
            settings.llm_provider_profiles, settings.llm_provider_priority
        )
        return cls(
            profiles,
            priority,
            credentials={"endpoint-primary": settings.llm_endpoint_api_key},
        )

    def provider(self, profile_id: str):
        return self._providers[profile_id]

    def slot(self, profile_id: str) -> Semaphore:
        return self._slots[profile_id]

    def sanitized_summary(self) -> list[dict]:
        return [
            {
                "id": profile.profile_id,
                "kind": profile.kind,
                "model": profile.model,
                "contextCapacity": profile.context_capacity,
                "outputCapacity": profile.output_capacity,
                "requestTimeoutCapSeconds": profile.request_timeout_cap_seconds,
                "profileDigest": profile.profile_digest,
            }
            for profile in self.profiles.values()
        ]

    def _build(self, profile: LLMProviderProfile):
        api_key = self._credentials.get(profile.profile_id, "")
        config = LLMRequestConfig(
            base_url=profile.base_url,
            model=profile.model,
            api_key=api_key,
            timeout_seconds=profile.request_timeout_cap_seconds,
            max_retries=profile.max_retries,
            retry_backoff_seconds=profile.retry_backoff_seconds,
            context_length=profile.context_capacity,
            max_output_tokens=profile.output_capacity,
            reasoning_mode="disabled",
            supports_reasoning_control=profile.supports_reasoning_control,
        )
        if profile.compatibility == "openai":
            return OpenAICompatibleLLMProvider(config)
        if profile.compatibility in {"custom", "custom-json"}:
            return CustomJSONEndpointLLMProvider(config)
        raise LLMRegistryConfigError(
            f"unsupported compatibility for profile {profile.profile_id}:{profile.compatibility}"
        )
