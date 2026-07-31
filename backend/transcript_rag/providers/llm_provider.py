from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from threading import Lock, Semaphore
from typing import Callable

from prometheus_client import Counter, Histogram

from backend.configs.settings import Settings
from backend.providers.circuit_breaker import CircuitBreaker
from backend.providers.llm.registry import LLMProviderRegistry
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.dtos.contracts import (
    TranscriptAnswerAttempt,
    TranscriptAnswerExecution,
)


logger = logging.getLogger(__name__)
TranscriptAnswerValidator = Callable[[dict], tuple[str, ...]]

TRANSCRIPT_ANSWER_ATTEMPTS = Counter(
    "omnicall_transcript_answer_attempt_total",
    "Transcript RAG answer generation attempts",
    ["profile_id", "outcome"],
)
TRANSCRIPT_ANSWER_DURATION = Histogram(
    "omnicall_transcript_answer_attempt_duration_seconds",
    "Transcript RAG answer generation attempt duration",
    ["profile_id"],
)
_BREAKERS: dict[str, CircuitBreaker] = {}
_BREAKERS_LOCK = Lock()
_MODEL_RESPONSE_ERROR_CODES = frozenset(
    {
        "llm_content_invalid_json",
        "llm_content_not_object",
        "llm_empty_content",
        "llm_output_exhausted",
        "llm_response_invalid_json",
    }
)


class TranscriptAnswerProviderError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        attempts: tuple[TranscriptAnswerAttempt, ...] = (),
        validation_errors: tuple[str, ...] = (),
    ) -> None:
        super().__init__(code)
        self.code = code
        self.attempts = attempts
        self.validation_errors = validation_errors


@dataclass(frozen=True)
class TranscriptModelCandidate:
    profile_id: str
    provider: object
    provider_name: str
    model_name: str
    timeout_cap_seconds: float
    context_capacity: int
    output_capacity: int
    slot: Semaphore


class TranscriptAnswerExecutor:
    """Single-endpoint structured-output executor owned by Transcript RAG."""

    def __init__(
        self,
        candidate: TranscriptModelCandidate,
        *,
        settings: Settings,
        transcript_settings: TranscriptRAGSettings,
    ) -> None:
        self.candidate = candidate
        self.settings = settings
        self.transcript_settings = transcript_settings

    @classmethod
    def from_registry(
        cls,
        registry: LLMProviderRegistry,
        *,
        settings: Settings,
        transcript_settings: TranscriptRAGSettings,
    ) -> "TranscriptAnswerExecutor":
        profile_id = registry.priority[0]
        profile = registry.profiles[profile_id]
        candidate = TranscriptModelCandidate(
            profile_id=profile_id,
            provider=registry.provider(profile_id),
            provider_name=registry.provider(profile_id).provider_name,
            model_name=registry.provider(profile_id).model_name,
            timeout_cap_seconds=profile.request_timeout_cap_seconds,
            context_capacity=profile.context_capacity,
            output_capacity=profile.output_capacity,
            slot=registry.slot(profile_id),
        )
        return cls(
            candidate,
            settings=settings,
            transcript_settings=transcript_settings,
        )

    @classmethod
    def from_explicit_provider(
        cls,
        provider,
        *,
        settings: Settings,
        transcript_settings: TranscriptRAGSettings,
    ) -> "TranscriptAnswerExecutor":
        return cls(
            TranscriptModelCandidate(
                profile_id="explicit-transcript-provider",
                provider=provider,
                provider_name=provider.provider_name,
                model_name=provider.model_name,
                timeout_cap_seconds=(
                    transcript_settings.answer_attempt_timeout_seconds
                ),
                context_capacity=1_000_000,
                output_capacity=1_000_000,
                slot=Semaphore(1),
            ),
            settings=settings,
            transcript_settings=transcript_settings,
        )

    def generate(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        response_schema: dict,
        validator: TranscriptAnswerValidator,
        deadline_monotonic: float | None = None,
    ) -> TranscriptAnswerExecution:
        contract_prompt = (
            f"{system_prompt}\n"
            "Return exactly one JSON object matching this JSON Schema. Include "
            "every required field even when its value is an empty string or "
            "empty array:\n"
            f"{json.dumps(response_schema, ensure_ascii=False, separators=(',', ':'))}"
        )
        stage_deadline = (
            time.monotonic()
            + self.transcript_settings.answer_stage_deadline_seconds
        )
        if deadline_monotonic is not None:
            stage_deadline = min(stage_deadline, deadline_monotonic)
        estimated_tokens = _estimated_tokens(
            contract_prompt,
            user_prompt,
            response_schema,
        )
        candidate = self.candidate
        if (
            candidate.context_capacity
            < estimated_tokens + self.transcript_settings.answer_max_output_tokens
            or candidate.output_capacity
            < self.transcript_settings.answer_max_output_tokens
        ):
            raise TranscriptAnswerProviderError(
                "transcript_answer_no_capable_candidate"
            )

        attempts: list[TranscriptAnswerAttempt] = []
        validation_errors: tuple[str, ...] = ()
        for repair_index in range(
            self.transcript_settings.answer_repair_count + 1
        ):
            remaining = stage_deadline - time.monotonic()
            if remaining <= 0:
                raise TranscriptAnswerProviderError(
                    "transcript_answer_stage_deadline_exhausted",
                    attempts=tuple(attempts),
                    validation_errors=validation_errors,
                )
            timeout = min(
                candidate.timeout_cap_seconds,
                self.transcript_settings.answer_attempt_timeout_seconds,
                remaining,
            )
            started = time.perf_counter()
            acquired = candidate.slot.acquire(timeout=max(0.001, remaining))
            if not acquired:
                attempt = _attempt(
                    candidate,
                    started=started,
                    timeout=timeout,
                    outcome="provider_error",
                    repair=repair_index > 0,
                    error_code="transcript_answer_concurrency_deadline",
                )
                attempts.append(attempt)
                _observe(attempt)
                break
            try:
                repair_prompt = user_prompt
                if validation_errors:
                    repair_prompt = (
                        f"{user_prompt}\n"
                        "The previous response failed this Transcript RAG "
                        "contract: "
                        + "; ".join(validation_errors)[:800]
                    )
                try:
                    payload = _breaker_for(
                        candidate,
                        settings=self.settings,
                    ).call(
                        lambda: candidate.provider.generate_json(
                            system_prompt=contract_prompt,
                            user_prompt=repair_prompt,
                            temperature=0,
                            timeout_seconds=timeout,
                            max_output_tokens=(
                                self.transcript_settings.answer_max_output_tokens
                            ),
                            response_schema=response_schema,
                        )
                    )
                except Exception as exc:
                    error_code = _error_code(exc)
                    outcome = (
                        "contract_error"
                        if error_code in _MODEL_RESPONSE_ERROR_CODES
                        else "provider_error"
                    )
                    attempt = _attempt(
                        candidate,
                        started=started,
                        timeout=timeout,
                        outcome=outcome,
                        repair=repair_index > 0,
                        error_code=error_code,
                        validation_errors=(
                            (error_code,)
                            if outcome == "contract_error"
                            else ()
                        ),
                    )
                    attempts.append(attempt)
                    _observe(attempt)
                    if outcome == "contract_error":
                        validation_errors = (error_code,)
                        continue
                    break

                validation_errors = (
                    validator(payload)
                    if isinstance(payload, dict)
                    else ("response_not_object",)
                )
                if not validation_errors:
                    attempt = _attempt(
                        candidate,
                        started=started,
                        timeout=timeout,
                        outcome="success",
                        repair=repair_index > 0,
                    )
                    attempts.append(attempt)
                    _observe(attempt)
                    return TranscriptAnswerExecution(
                        payload=payload,
                        profile_id=candidate.profile_id,
                        provider=candidate.provider_name,
                        model=candidate.model_name,
                        attempts=tuple(attempts),
                    )
                attempt = _attempt(
                    candidate,
                    started=started,
                    timeout=timeout,
                    outcome="contract_error",
                    repair=repair_index > 0,
                    error_code="transcript_answer_contract_invalid",
                    validation_errors=validation_errors,
                )
                attempts.append(attempt)
                _observe(attempt)
            finally:
                candidate.slot.release()

        raise TranscriptAnswerProviderError(
            "transcript_answer_candidates_exhausted",
            attempts=tuple(attempts),
            validation_errors=validation_errors,
        )


def get_transcript_answer_provider(
    settings: Settings,
    *,
    transcript_settings: TranscriptRAGSettings | None = None,
    explicit_provider=None,
    registry: LLMProviderRegistry | None = None,
) -> TranscriptAnswerExecutor:
    transcript_settings = (
        transcript_settings or TranscriptRAGSettings.from_app_settings(settings)
    )
    if explicit_provider is not None:
        return TranscriptAnswerExecutor.from_explicit_provider(
            explicit_provider,
            settings=settings,
            transcript_settings=transcript_settings,
        )
    return TranscriptAnswerExecutor.from_registry(
        registry or LLMProviderRegistry.from_settings(settings),
        settings=settings,
        transcript_settings=transcript_settings,
    )


def _breaker_for(
    candidate: TranscriptModelCandidate,
    *,
    settings: Settings,
) -> CircuitBreaker:
    key = (
        f"transcript-answer:{candidate.profile_id}:"
        f"{candidate.provider_name}:{candidate.model_name}"
    )
    with _BREAKERS_LOCK:
        breaker = _BREAKERS.get(key)
        if breaker is None:
            breaker = CircuitBreaker(
                key,
                failure_threshold=settings.circuit_breaker_failure_threshold,
                recovery_seconds=settings.circuit_breaker_recovery_seconds,
                enabled=settings.circuit_breaker_enabled,
            )
            _BREAKERS[key] = breaker
        return breaker


def _attempt(
    candidate: TranscriptModelCandidate,
    *,
    started: float,
    timeout: float,
    outcome: str,
    repair: bool,
    error_code: str | None = None,
    validation_errors: tuple[str, ...] = (),
) -> TranscriptAnswerAttempt:
    return TranscriptAnswerAttempt(
        profile_id=candidate.profile_id,
        provider=candidate.provider_name,
        model=candidate.model_name,
        outcome=outcome,
        duration_ms=round((time.perf_counter() - started) * 1000),
        timeout_seconds=round(timeout, 3),
        repair=repair,
        error_code=error_code,
        validation_errors=validation_errors,
    )


def _observe(attempt: TranscriptAnswerAttempt) -> None:
    TRANSCRIPT_ANSWER_ATTEMPTS.labels(
        profile_id=attempt.profile_id,
        outcome=attempt.outcome,
    ).inc()
    TRANSCRIPT_ANSWER_DURATION.labels(
        profile_id=attempt.profile_id
    ).observe(attempt.duration_ms / 1000)
    logger.info(
        "transcript_answer_attempt profile_id=%s provider=%s model=%s "
        "timeout_seconds=%.3f duration_ms=%d outcome=%s error_code=%s repair=%s",
        attempt.profile_id,
        attempt.provider,
        attempt.model,
        attempt.timeout_seconds,
        attempt.duration_ms,
        attempt.outcome,
        attempt.error_code,
        attempt.repair,
    )


def _error_code(exc: Exception) -> str:
    return str(getattr(exc, "code", type(exc).__name__))[:120]


def _estimated_tokens(
    system_prompt: str,
    user_prompt: str,
    response_schema: dict,
) -> int:
    characters = len(system_prompt) + len(user_prompt)
    characters += len(
        json.dumps(response_schema, ensure_ascii=False, separators=(",", ":"))
    )
    return max(1, (characters + 3) // 4)
