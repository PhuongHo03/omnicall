from __future__ import annotations

import re
import time
import unicodedata

from backend.transcript_rag.agent.state import TranscriptEvidenceLedger
from backend.transcript_rag.configs.settings import TranscriptRAGSettings
from backend.transcript_rag.dtos.agent_contracts import AgentToolCall
from backend.transcript_rag.dtos.contracts import TranscriptRAGResult
from backend.transcript_rag.providers.agent_provider import (
    TranscriptAgentProvider,
    execution_metadata,
)
from backend.transcript_rag.providers.llm_provider import (
    TranscriptAnswerProviderError,
)
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)
from backend.transcript_rag.services.language import (
    LanguageResolution,
    TranscriptLanguageService,
    detect_language,
)
from backend.transcript_rag.services.privacy import (
    TranscriptEvidencePrivacyService,
    explicitly_requests_sensitive_data,
)
from backend.transcript_rag.services.verification import (
    TranscriptAnswerVerifier,
    attach_quote_catalog,
)
from backend.transcript_rag.tools.catalog import TranscriptAgentToolCatalog


class TranscriptAgentOrchestrator:
    """Bounded decide-act-review loop over the closed Transcript RAG toolset."""

    def __init__(
        self,
        *,
        provider: TranscriptAgentProvider,
        tools: TranscriptAgentToolCatalog,
        repository: TranscriptRAGRepository,
        settings: TranscriptRAGSettings,
    ) -> None:
        self.provider = provider
        self.tools = tools
        self.repository = repository
        self.settings = settings
        self.languages = TranscriptLanguageService()
        self.privacy = TranscriptEvidencePrivacyService()
        self.last_metadata: dict = {}

    def run(
        self,
        *,
        meeting_id: str,
        owner_user_id: str,
        question: str,
        history,
        language_fallback: LanguageResolution,
        deadline_monotonic: float | None,
        stage_callback=None,
    ) -> TranscriptRAGResult:
        started = time.perf_counter()
        stages: list[dict] = []
        history_payload = _history_payload(history)
        if stage_callback:
            stage_callback("agent_planning")
        planning_started = time.perf_counter()
        decision_execution = None
        try:
            decision, decision_execution = self.provider.decide(
                question=question,
                history=history_payload,
                language_fallback=language_fallback,
                max_goals=self.settings.agent_max_goals,
                deadline_monotonic=deadline_monotonic,
            )
            planning_details = {
                "action": decision.action,
                "goalCount": len(decision.goals),
                "toolCount": len(decision.tool_calls),
                "responseLanguage": decision.response_language,
                "languageSource": decision.language_source,
                "languageConfidence": decision.language_confidence,
                "sensitiveDataRequested": decision.sensitive_data_requested,
                "execution": execution_metadata(decision_execution),
            }
        except Exception as exc:
            planning_details = _execution_error_details(exc)
            stages.append(
                _stage(
                    "agent_planning",
                    "failed",
                    planning_started,
                    planning_details,
                )
            )
            self.last_metadata = {
                "route": "model_error",
                "roundCount": 0,
                "responseLanguage": language_fallback.code,
                "durationMs": _elapsed_ms(started),
                "stages": stages,
            }
            return _model_failure_result(
                exc,
                response_language=language_fallback.code,
            )
        response_language = decision.response_language
        sensitive_data_requested = bool(
            decision.sensitive_data_requested
            and explicitly_requests_sensitive_data(question)
        )
        stages.append(
            _stage(
                "agent_planning",
                "succeeded",
                planning_started,
                planning_details,
                provider=(
                    decision_execution.provider
                ),
                model=(
                    decision_execution.model
                ),
            )
        )

        if decision.action == "respond":
            result = TranscriptRAGResult(
                answer=decision.direct_answer or "",
                evidence_state="direct",
                answer_origin_kind="llm_synthesis",
                answer_quality="accepted",
                provider=decision_execution.provider,
                model=decision_execution.model,
            )
            self.last_metadata = {
                "route": "direct",
                "roundCount": 0,
                "responseLanguage": response_language,
                "durationMs": _elapsed_ms(started),
                "stages": stages,
            }
            return result

        goals = decision.goals
        pending_calls = decision.tool_calls
        if stage_callback:
            stage_callback(
                "agent_planning",
                {
                    "action": decision.action,
                    "goalCount": len(goals),
                    "tools": [call.tool for call in pending_calls],
                },
            )
        ledger = TranscriptEvidenceLedger(
            max_chunks=self.settings.agent_max_evidence_chunks,
            max_tool_calls=self.settings.agent_max_tool_calls,
            max_chars=self.settings.answer_context_max_chars,
        )
        verifier = TranscriptAnswerVerifier(
            self.repository,
            meeting_id=meeting_id,
            owner_user_id=owner_user_id,
        )
        best_result: TranscriptRAGResult | None = None
        last_review_details: dict = {}
        revision_instructions: tuple[str, ...] = ()
        final_answer_quality = "incomplete"
        rounds_completed = 0
        quotable_text: dict[str, str] = {}

        for round_index in range(self.settings.agent_max_rounds):
            if _deadline_exhausted(deadline_monotonic):
                break
            rounds_completed = round_index + 1
            if stage_callback:
                stage_callback(
                    "agent_tools",
                    {
                        "round": rounds_completed,
                        "tools": [call.tool for call in pending_calls],
                    },
                )
            tool_started = time.perf_counter()
            executed = 0
            executed_tools: list[str] = []
            round_execution_start = len(ledger.executions)
            for call in pending_calls:
                if not ledger.should_execute(call):
                    continue
                records, execution = self.tools.execute(
                    call=call,
                    meeting_id=meeting_id,
                    owner_user_id=owner_user_id,
                )
                ledger.record(call, records, execution)
                executed += 1
                executed_tools.append(call.tool)
                if ledger.remaining_tool_calls <= 0:
                    break
            if stage_callback:
                stage_callback(
                    "agent_tools",
                    {
                        "round": rounds_completed,
                        "tools": executed_tools,
                        "executedCallCount": executed,
                        "evidenceCount": len(ledger.records),
                    },
                )
            ledger_trace = ledger.trace_payload()
            round_trace = {
                **ledger_trace,
                "executionScope": "round",
                "toolCallCount": executed,
                "executions": ledger_trace["executions"][
                    round_execution_start:
                ],
            }
            stages.append(
                _stage(
                    "agent_tools",
                    "succeeded" if ledger.records else "insufficient",
                    tool_started,
                    {
                        "round": rounds_completed,
                        "executedCallCount": executed,
                        **round_trace,
                    },
                )
            )
            if not ledger.records:
                break

            if stage_callback:
                stage_callback(
                    "agent_synthesis",
                    {"round": rounds_completed},
                )
            synthesis_started = time.perf_counter()
            allowed = {
                record.chunk_id: record for record in ledger.records
            }
            evidence_payload, pii_redaction_count = self.privacy.prepare(
                ledger.evidence_payload(),
                allow_sensitive=sensitive_data_requested,
            )
            quotable_text = {
                item["chunkId"]: item.get("text", "")
                for item in evidence_payload
                if isinstance(item.get("chunkId"), str)
            }
            quote_catalog = attach_quote_catalog(evidence_payload)
            if not quote_catalog:
                stages.append(
                    _stage(
                        "agent_synthesis",
                        "failed",
                        synthesis_started,
                        {
                            "round": rounds_completed,
                            "error": "no_safe_quote_candidates",
                            "piiRedactionCount": pii_redaction_count,
                        },
                    )
                )
                break
            try:
                synthesis_execution = self.provider.synthesize(
                    question=question,
                    goals=goals,
                    evidence=evidence_payload,
                    language=response_language,
                    revision_instructions=revision_instructions,
                    deadline_monotonic=deadline_monotonic,
                    validator=lambda payload: verifier.validate_payload(
                        payload,
                        allowed,
                        quotable_text,
                        quote_catalog,
                    ),
                )
                payload = synthesis_execution.payload
                best_result = TranscriptRAGResult(
                    answer=verifier.build_answer(payload),
                    evidence_state="grounded",
                    answer_origin_kind="llm_synthesis",
                    answer_quality="pending_review",
                    citations=verifier.build_citations(payload, allowed),
                    retrieved_chunk_ids=tuple(allowed),
                    provider=synthesis_execution.provider,
                    model=synthesis_execution.model,
                )
                stages.append(
                    _stage(
                        "agent_synthesis",
                        "succeeded",
                        synthesis_started,
                        {
                            "round": rounds_completed,
                            "sentenceCount": len(payload["sentences"]),
                            "citationCount": len(best_result.citations),
                            "piiRedactionCount": pii_redaction_count,
                            "revisionInstructionCount": len(
                                revision_instructions
                            ),
                            "execution": execution_metadata(
                                synthesis_execution
                            ),
                        },
                        provider=synthesis_execution.provider,
                        model=synthesis_execution.model,
                    )
                )
            except Exception as exc:
                error_details = _execution_error_details(
                    exc,
                    round_number=rounds_completed,
                )
                stages.append(
                    _stage(
                        "agent_synthesis",
                        "failed",
                        synthesis_started,
                        error_details,
                    )
                )
                self.last_metadata = {
                    "route": "model_error",
                    "roundCount": rounds_completed,
                    "responseLanguage": response_language,
                    "ledger": ledger.trace_payload(),
                    "durationMs": _elapsed_ms(started),
                    "stages": stages,
                }
                return _model_failure_result(
                    exc,
                    response_language=response_language,
                )

            if stage_callback:
                stage_callback(
                    "agent_review",
                    {"round": rounds_completed},
                )
            review_started = time.perf_counter()
            language_match = self.languages.matches(
                best_result.answer,
                response_language,
            )
            if language_match is False:
                revision_instructions = (
                    f"Rewrite every answer sentence in {response_language}.",
                    "Preserve the supported facts and exact evidence quotes.",
                )
                last_review_details = {
                    "round": rounds_completed,
                    "action": "rewrite",
                    "reasonCode": "deterministic_language_mismatch",
                    "responseLanguage": response_language,
                    "revisionInstructions": list(revision_instructions),
                    "nextToolCount": 0,
                }
                stages.append(
                    _stage(
                        "agent_review",
                        "rewrite",
                        review_started,
                        last_review_details,
                        provider="deterministic",
                    )
                )
                final_answer_quality = "needs_rewrite"
                pending_calls = ()
                continue
            try:
                review, review_execution = self.provider.review(
                    question=question,
                    goals=goals,
                    draft=payload,
                    evidence=evidence_payload,
                    attempted_tools=ledger.trace_payload(),
                    language=response_language,
                    deadline_monotonic=deadline_monotonic,
                )
                last_review_details = {
                    "round": rounds_completed,
                    "action": review.action,
                    "reasonCode": review.reason_code,
                    "revisionInstructions": list(
                        review.revision_instructions
                    ),
                    "missingEvidence": list(review.missing_evidence),
                    "nextToolCount": len(review.tool_calls),
                    "execution": execution_metadata(review_execution),
                }
                stages.append(
                    _stage(
                        "agent_review",
                        review.action,
                        review_started,
                        last_review_details,
                        provider=review_execution.provider,
                        model=review_execution.model,
                    )
                )
                if review.action == "accept":
                    best_result = TranscriptRAGResult(
                        **{
                            **best_result.__dict__,
                            "answer_quality": "accepted",
                        }
                    )
                    self.last_metadata = {
                        "route": "agentic_rag",
                        "roundCount": rounds_completed,
                        "responseLanguage": response_language,
                        "review": last_review_details,
                        "ledger": ledger.trace_payload(),
                        "durationMs": _elapsed_ms(started),
                        "stages": stages,
                    }
                    return best_result
                if review.action == "rewrite":
                    revision_instructions = review.revision_instructions
                    pending_calls = ()
                    final_answer_quality = "needs_rewrite"
                    continue
                if review.action == "retrieve":
                    revision_instructions = ()
                    pending_calls = tuple(
                        call
                        for call in review.tool_calls
                        if ledger.should_execute(call)
                    )
                    final_answer_quality = "incomplete"
                    if pending_calls:
                        continue
                if review.action == "stop_insufficient" or not pending_calls:
                    final_answer_quality = "incomplete"
                    break
            except Exception as exc:
                last_review_details = {
                    "round": rounds_completed,
                    "error": type(exc).__name__,
                }
                stages.append(
                    _stage(
                        "agent_review",
                        "failed",
                        review_started,
                        last_review_details,
                    )
                )
                break

        if best_result is not None:
            best_result = TranscriptRAGResult(
                **{
                    **best_result.__dict__,
                    "evidence_state": "grounded",
                    "answer_quality": final_answer_quality,
                }
            )
        elif ledger.records:
            best_result = _extractive_fallback(
                question,
                ledger.records,
                verifier=verifier,
                quotable_text=quotable_text,
                response_language=response_language,
            )
        else:
            best_result = TranscriptRAGResult(
                answer=(
                    "Không tìm thấy đủ bằng chứng trong transcript để trả lời."
                    if response_language == "vi"
                    else "There is not enough transcript evidence to answer."
                ),
                evidence_state="not_enough_evidence",
                answer_origin_kind="control",
                answer_quality="insufficient",
            )
        self.last_metadata = {
            "route": "agentic_rag",
            "roundCount": rounds_completed,
            "responseLanguage": response_language,
            "review": last_review_details,
            "ledger": ledger.trace_payload(),
            "durationMs": _elapsed_ms(started),
            "stages": stages,
        }
        return best_result


def _history_payload(history) -> list[dict]:
    output: list[dict] = []
    for item in list(history or ())[-6:]:
        role = getattr(item, "role", None)
        content = getattr(item, "content", None)
        if role in {"user", "assistant"} and isinstance(content, str):
            output.append(
                {
                    "role": role,
                    "content": content[:2000],
                }
            )
    return output


def _execution_error_details(
    exc: Exception,
    *,
    round_number: int | None = None,
) -> dict:
    details: dict = {"error": type(exc).__name__}
    if round_number is not None:
        details["round"] = round_number
    if isinstance(exc, TranscriptAnswerProviderError):
        details.update(
            {
                "errorCode": exc.code,
                "validationErrors": list(exc.validation_errors),
                "attempts": [
                    {
                        "profileId": attempt.profile_id,
                        "provider": attempt.provider,
                        "model": attempt.model,
                        "outcome": attempt.outcome,
                        "durationMs": attempt.duration_ms,
                        "repair": attempt.repair,
                        "errorCode": attempt.error_code,
                        "validationErrors": list(attempt.validation_errors),
                    }
                    for attempt in exc.attempts
                ],
            }
        )
    return details


def _model_failure_result(
    exc: Exception,
    *,
    response_language: str,
) -> TranscriptRAGResult:
    provider_unavailable = (
        isinstance(exc, TranscriptAnswerProviderError)
        and any(attempt.outcome == "provider_error" for attempt in exc.attempts)
    )
    error_code = (
        "model_unavailable" if provider_unavailable else "model_response_invalid"
    )
    if response_language == "vi":
        answer = (
            "Dịch vụ mô hình ngôn ngữ hiện không khả dụng. Vui lòng thử lại sau."
            if provider_unavailable
            else "Mô hình không tạo được câu trả lời hợp lệ. Vui lòng thử lại sau."
        )
    else:
        answer = (
            "The language model service is currently unavailable. Please try again later."
            if provider_unavailable
            else "The model could not produce a valid answer. Please try again later."
        )
    return TranscriptRAGResult(
        answer=answer,
        evidence_state="error",
        answer_origin_kind="control",
        terminal_status="error",
        answer_quality="insufficient",
        error_code=error_code,
    )


def _extractive_fallback(
    question: str,
    records: list,
    *,
    verifier: TranscriptAnswerVerifier,
    quotable_text: dict[str, str],
    response_language: str,
) -> TranscriptRAGResult:
    query_tokens = _meaningful_tokens(question)
    candidates: list[tuple[int, int, object, str]] = []
    for record in records:
        safe_text = quotable_text.get(record.chunk_id, "")
        for line_index, line in enumerate(safe_text.splitlines()):
            quote = line.strip()
            if not quote:
                continue
            overlap = len(query_tokens & _meaningful_tokens(quote))
            if overlap:
                candidates.append((overlap, -line_index, record, quote[:1200]))
    if not candidates:
        return _insufficient_fallback(response_language)
    _score, _line_rank, record, quote = max(
        candidates,
        key=lambda item: (item[0], item[1]),
    )
    quote_language = detect_language(quote)
    if (
        quote_language is not None
        and quote_language != response_language.split("-", 1)[0]
    ):
        return _insufficient_fallback(response_language)
    payload = {
        "sentences": [
            {
                "text": quote,
                "evidence": [
                    {
                        "chunkId": record.chunk_id,
                        "quote": quote,
                    }
                ],
            }
        ]
    }
    return TranscriptRAGResult(
        answer=quote,
        evidence_state="partial",
        answer_origin_kind="extractive_fallback",
        answer_quality="incomplete",
        citations=verifier.build_citations(
            payload,
            {record.chunk_id: record},
        ),
        retrieved_chunk_ids=(record.chunk_id,),
        provider="deterministic",
        model="transcript-agent-extractive-fallback",
    )


def _insufficient_fallback(response_language: str) -> TranscriptRAGResult:
    return TranscriptRAGResult(
        answer=(
            "Không thể tạo câu trả lời có liên quan và được xác minh từ "
            "transcript hiện có."
            if response_language.split("-", 1)[0] == "vi"
            else
            "A relevant, verified answer could not be produced from the "
            "available transcript."
        ),
        evidence_state="not_enough_evidence",
        answer_origin_kind="control",
        answer_quality="insufficient",
        provider="deterministic",
        model="transcript-agent-relevance-guard",
    )


_FALLBACK_STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "bao",
    "bi",
    "cai",
    "co",
    "cua",
    "cuoc",
    "da",
    "day",
    "duoc",
    "gi",
    "have",
    "ho",
    "is",
    "la",
    "mot",
    "nay",
    "nguoi",
    "nhung",
    "noi",
    "of",
    "the",
    "tham",
    "this",
    "to",
    "trong",
    "what",
}


def _meaningful_tokens(text: str) -> set[str]:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    ascii_text = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    )
    return {
        token
        for token in re.findall(r"[a-z0-9]{2,}", ascii_text)
        if token not in _FALLBACK_STOP_WORDS
    }


def _deadline_exhausted(deadline: float | None) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _stage(
    name: str,
    status: str,
    started: float,
    details: dict,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> dict:
    return {
        "stage": name,
        "status": status,
        "durationMs": _elapsed_ms(started),
        "provider": provider,
        "model": model,
        "details": details,
    }


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
