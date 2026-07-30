from __future__ import annotations

import json
from copy import deepcopy

from backend.transcript_rag.dtos.agent_contracts import (
    AgentDecision,
    AgentReview,
    AgentToolCall,
)
from backend.transcript_rag.providers.llm_provider import TranscriptAnswerExecutor
from backend.transcript_rag.services.language import (
    LanguageResolution,
    TranscriptLanguageService,
    normalize_language_code,
)
from backend.transcript_rag.tools.catalog import (
    TOOL_NAMES,
    tool_definitions_for_prompt,
    validate_tool_arguments,
)


_TOOL_CALL_SCHEMA = {
    "type": "object",
    "properties": {
        "tool": {"type": "string", "enum": sorted(TOOL_NAMES)},
        "arguments": {"type": "object"},
    },
    "required": ["tool", "arguments"],
    "additionalProperties": False,
}
_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["respond", "retrieve"]},
        "directAnswer": {"type": "string"},
        "responseLanguage": {
            "type": "string",
            "minLength": 2,
            "maxLength": 12,
        },
        "languageSource": {
            "type": "string",
            "enum": [
                "current_question",
                "conversation_history",
                "system_fallback",
            ],
        },
        "languageConfidence": {
            "type": "number",
            "minimum": 0,
            "maximum": 1,
        },
        "sensitiveDataRequested": {"type": "boolean"},
        "goals": {
            "type": "array",
            "maxItems": 4,
            "items": {"type": "string"},
        },
        "toolCalls": {
            "type": "array",
            "maxItems": 3,
            "items": _TOOL_CALL_SCHEMA,
        },
    },
    "required": [
        "action",
        "directAnswer",
        "responseLanguage",
        "languageSource",
        "languageConfidence",
        "sensitiveDataRequested",
        "goals",
        "toolCalls",
    ],
    "additionalProperties": False,
}
_ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "sentences": {
            "type": "array",
            "minItems": 1,
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 1600,
                    },
                    "evidence": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 6,
                        "items": {
                        "type": "object",
                        "properties": {
                            "quoteId": {"type": "string"},
                        },
                        "required": ["quoteId"],
                        "additionalProperties": False,
                        },
                    },
                },
                "required": ["text", "evidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["sentences"],
    "additionalProperties": False,
}
_REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "accept",
                "rewrite",
                "retrieve",
                "stop_insufficient",
            ],
        },
        "reasonCode": {
            "type": "string",
            "enum": [
                "complete",
                "needs_clarity",
                "needs_coverage",
                "missing_evidence",
                "transcript_insufficient",
            ],
        },
        "revisionInstructions": {
            "type": "array",
            "maxItems": 6,
            "items": {"type": "string"},
        },
        "missingEvidence": {
            "type": "array",
            "maxItems": 6,
            "items": {"type": "string"},
        },
        "toolCalls": {
            "type": "array",
            "maxItems": 3,
            "items": _TOOL_CALL_SCHEMA,
        },
    },
    "required": [
        "action",
        "reasonCode",
        "revisionInstructions",
        "missingEvidence",
        "toolCalls",
    ],
    "additionalProperties": False,
}


class TranscriptAgentProvider:
    def __init__(self, executor: TranscriptAnswerExecutor) -> None:
        self.executor = executor
        self.languages = TranscriptLanguageService()

    def decide(
        self,
        *,
        question: str,
        history: list[dict],
        language_fallback: LanguageResolution,
        max_goals: int,
        deadline_monotonic: float | None,
    ):
        prompt = {
            "question": question,
            "languageMode": "auto",
            "languageFallback": {
                "code": language_fallback.code,
                "source": language_fallback.source,
                "confidence": language_fallback.confidence,
            },
            "conversationHistory": history,
            "meetingTools": tool_definitions_for_prompt(),
            "maxGoals": max_goals,
        }
        execution = self.executor.generate(
            system_prompt=(
                "You are the routing and planning agent for a meeting assistant. "
                "Reason about the user's actual intent rather than matching fixed "
                "phrases. Resolve responseLanguage automatically from the current "
                "question; for language-neutral short follow-ups inherit the most "
                "recent clear conversation language. Return a lowercase ISO 639-1 "
                "language code, its source, and confidence. Choose action=respond "
                "when the request can be answered socially or conversationally "
                "without meeting evidence, and write directAnswer in the resolved "
                "language. Choose action=retrieve "
                "when any claim about the meeting, transcript, participants, times, "
                "topics, outcomes, or prior meeting context requires evidence. In "
                "that case define concise goals and select the smallest useful set "
                "of closed tools. Set sensitiveDataRequested=true only when the "
                "current user explicitly asks for contact or identity details. "
                "Never answer meeting facts from model memory."
            ),
            user_prompt=json.dumps(prompt, ensure_ascii=False),
            response_schema=_DECISION_SCHEMA,
            validator=lambda payload: _validate_decision(
                payload,
                max_goals=max_goals,
                language_fallback=language_fallback,
                languages=self.languages,
            ),
            deadline_monotonic=deadline_monotonic,
        )
        payload = execution.payload
        language = self.languages.normalize_model_resolution(
            code=payload.get("responseLanguage"),
            source=payload.get("languageSource"),
            confidence=payload.get("languageConfidence"),
            fallback=language_fallback,
        )
        return AgentDecision(
            action=payload["action"],
            response_language=language.code,
            language_source=language.source,
            language_confidence=language.confidence,
            sensitive_data_requested=payload["sensitiveDataRequested"],
            direct_answer=(
                payload["directAnswer"].strip()
                if isinstance(payload.get("directAnswer"), str)
                and payload["directAnswer"].strip()
                else None
            ),
            goals=tuple(item.strip() for item in payload["goals"] if item.strip()),
            tool_calls=_tool_calls(payload["toolCalls"]),
        ), execution

    def synthesize(
        self,
        *,
        question: str,
        goals: tuple[str, ...],
        evidence: list[dict],
        language: str,
        revision_instructions: tuple[str, ...] = (),
        validation_errors: tuple[str, ...] = (),
        deadline_monotonic: float | None,
        validator,
    ):
        prompt = {
            "question": question,
            "requestedLanguage": language,
            "goals": list(goals),
            "evidence": evidence,
            "revisionInstructions": list(revision_instructions),
            "previousValidationErrors": list(validation_errors),
        }
        response_schema = deepcopy(_ANSWER_SCHEMA)
        quote_ids = [
            quote.get("quoteId")
            for item in evidence
            for quote in item.get("quotes", [])
            if isinstance(quote, dict)
            and isinstance(quote.get("quoteId"), str)
        ]
        response_schema["properties"]["sentences"]["items"]["properties"][
            "evidence"
        ]["items"]["properties"]["quoteId"] = {
            "type": "string",
            "enum": list(dict.fromkeys(quote_ids)),
        }
        return self.executor.generate(
            system_prompt=(
                "Answer the user's question naturally and concisely in the "
                "requested language using only supplied transcript evidence. "
                "Each answer sentence may paraphrase, summarize, or translate, "
                "but must select one or more supporting quoteId values from the "
                "supplied closed quotes arrays. Never copy or rewrite quote "
                "text in the response. The "
                "optional context field is redacted context and must never be "
                "quoted. The speakers array contains distinct diarized voice "
                "labels and may be counted for participant-count questions, "
                "but a label is not a person's real name unless the transcript "
                "text states that name. Multiple quoteId values may belong to "
                "one chunk when several speakers occur there. Never construct "
                "or infer a quoteId. Cover every goal supported by the "
                "evidence. Do not expose unrelated personal data. If evidence is "
                "ambiguous, state that limitation rather than inventing details."
                " Follow every revisionInstruction exactly; those instructions "
                "come from the previous deterministic or coverage review."
            ),
            user_prompt=json.dumps(prompt, ensure_ascii=False),
            response_schema=response_schema,
            validator=validator,
            deadline_monotonic=deadline_monotonic,
        )

    def review(
        self,
        *,
        question: str,
        goals: tuple[str, ...],
        draft: dict,
        evidence: list[dict],
        attempted_tools: dict,
        language: str,
        deadline_monotonic: float | None,
    ):
        prompt = {
            "question": question,
            "requestedLanguage": language,
            "goals": list(goals),
            "draft": draft,
            "evidence": evidence,
            "attemptedTools": attempted_tools,
            "availableTools": tool_definitions_for_prompt(),
        }
        execution = self.executor.generate(
            system_prompt=(
                "You are a strict evidence-coverage reviewer for a meeting "
                "assistant. Deterministic backend checks have already validated "
                "quote identity and output language, so do not reassess either. "
                "Return exactly one next action. Use accept when the draft answers "
                "the question and covers every supported goal, with reasonCode "
                "complete. Use rewrite only "
                "for relevance, clarity, or coverage that existing evidence can "
                "fix, and provide concrete revisionInstructions. Use retrieve only "
                "when a specific missing evidence facet may be found by an untried "
                "tool, and include those tool calls. Use stop_insufficient when the "
                "transcript cannot supply the missing fact. Never retrieve merely "
                "to improve wording."
            ),
            user_prompt=json.dumps(prompt, ensure_ascii=False),
            response_schema=_REVIEW_SCHEMA,
            validator=_validate_review,
            deadline_monotonic=deadline_monotonic,
        )
        payload = execution.payload
        return AgentReview(
            action=payload["action"],
            reason_code=payload["reasonCode"].strip(),
            revision_instructions=tuple(
                item.strip()
                for item in payload["revisionInstructions"]
                if isinstance(item, str) and item.strip()
            ),
            missing_evidence=tuple(
                item.strip()
                for item in payload["missingEvidence"]
                if isinstance(item, str) and item.strip()
            ),
            tool_calls=_tool_calls(payload["toolCalls"]),
        ), execution


def execution_metadata(execution) -> dict:
    return {
        "profileId": execution.profile_id,
        "provider": execution.provider,
        "model": execution.model,
        "attempts": [
            {
                "profileId": attempt.profile_id,
                "provider": attempt.provider,
                "model": attempt.model,
                "outcome": attempt.outcome,
                "durationMs": attempt.duration_ms,
                "timeoutSeconds": attempt.timeout_seconds,
                "repair": attempt.repair,
                "errorCode": attempt.error_code,
                "validationErrors": list(attempt.validation_errors),
            }
            for attempt in execution.attempts
        ],
    }


def _validate_decision(
    payload: dict,
    *,
    max_goals: int,
    language_fallback: LanguageResolution,
    languages: TranscriptLanguageService,
) -> tuple[str, ...]:
    if payload.get("action") not in {"respond", "retrieve"}:
        return ("agent_action_invalid",)
    errors = list(_validate_tool_calls(payload.get("toolCalls")))
    goals = payload.get("goals")
    response_language = payload.get("responseLanguage")
    if not isinstance(response_language, str):
        errors.append("agent_response_language_required")
    else:
        if normalize_language_code(response_language) is None:
            errors.append("agent_response_language_invalid")
        normalized_language = languages.normalize_model_resolution(
            code=response_language,
            source=payload.get("languageSource"),
            confidence=payload.get("languageConfidence"),
            fallback=language_fallback,
        )
        if (
            language_fallback.source != "system_fallback"
            and language_fallback.confidence >= 0.75
            and normalized_language.code.split("-", 1)[0]
            != language_fallback.code.split("-", 1)[0]
        ):
            errors.append("agent_language_conflicts_detected_conversation")
        direct_answer = payload.get("directAnswer")
        if (
            payload.get("action") == "respond"
            and isinstance(direct_answer, str)
            and languages.matches(
                direct_answer,
                normalized_language.code,
            )
            is False
        ):
            errors.append("agent_direct_language_mismatch")
    if payload.get("languageSource") not in {
        "current_question",
        "conversation_history",
        "system_fallback",
    }:
        errors.append("agent_language_source_invalid")
    confidence = payload.get("languageConfidence")
    if (
        not isinstance(confidence, int | float)
        or isinstance(confidence, bool)
        or not 0 <= confidence <= 1
    ):
        errors.append("agent_language_confidence_invalid")
    if not isinstance(payload.get("sensitiveDataRequested"), bool):
        errors.append("agent_sensitive_data_flag_required")
    if not isinstance(goals, list) or len(goals) > max_goals:
        errors.append("agent_goals_invalid")
    if payload["action"] == "respond":
        if not isinstance(payload.get("directAnswer"), str) or not payload[
            "directAnswer"
        ].strip():
            errors.append("agent_direct_answer_required")
        if payload.get("toolCalls"):
            errors.append("agent_direct_tools_forbidden")
    else:
        if not isinstance(goals, list) or not goals:
            errors.append("agent_retrieval_goals_required")
        if not payload.get("toolCalls"):
            errors.append("agent_tool_calls_required")
    return tuple(errors)


def _validate_review(payload: dict) -> tuple[str, ...]:
    errors: list[str] = []
    action = payload.get("action")
    if action not in {
        "accept",
        "rewrite",
        "retrieve",
        "stop_insufficient",
    }:
        errors.append("agent_review_action_invalid")
    if not isinstance(payload.get("reasonCode"), str) or not payload[
        "reasonCode"
    ].strip():
        errors.append("agent_review_reason_required")
    elif payload["reasonCode"] not in {
        "complete",
        "needs_clarity",
        "needs_coverage",
        "missing_evidence",
        "transcript_insufficient",
    }:
        errors.append("agent_review_reason_invalid")
    instructions = payload.get("revisionInstructions")
    if not isinstance(instructions, list):
        errors.append("agent_review_instructions_invalid")
    if not isinstance(payload.get("missingEvidence"), list):
        errors.append("agent_review_missing_evidence_invalid")
    errors.extend(_validate_tool_calls(payload.get("toolCalls")))
    if action == "accept" and (
        payload.get("toolCalls")
        or payload.get("missingEvidence")
        or payload.get("revisionInstructions")
    ):
        errors.append("agent_review_accept_extras_forbidden")
    if action == "rewrite" and (
        not isinstance(instructions, list)
        or not any(isinstance(item, str) and item.strip() for item in instructions)
    ):
        errors.append("agent_review_rewrite_instructions_required")
    if action == "retrieve" and not payload.get("toolCalls"):
        errors.append("agent_review_retrieve_tools_required")
    if action in {"retrieve", "stop_insufficient"} and not payload.get(
        "missingEvidence"
    ):
        errors.append("agent_review_missing_evidence_required")
    if action in {"rewrite", "stop_insufficient"} and payload.get("toolCalls"):
        errors.append("agent_review_tools_forbidden")
    return tuple(errors)


def _validate_tool_calls(value) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ("agent_tool_calls_invalid",)
    errors: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            errors.append(f"agent_tool_{index}_invalid")
            continue
        if item.get("tool") not in TOOL_NAMES:
            errors.append(f"agent_tool_{index}_unknown")
        if not isinstance(item.get("arguments"), dict):
            errors.append(f"agent_tool_{index}_arguments_invalid")
            continue
        for error in validate_tool_arguments(
            item.get("tool"),
            item["arguments"],
        ):
            errors.append(f"agent_tool_{index}_{error}")
    return tuple(errors)


def _tool_calls(value: list[dict]) -> tuple[AgentToolCall, ...]:
    return tuple(
        AgentToolCall(
            tool=item["tool"],
            arguments=dict(item["arguments"]),
        )
        for item in value
    )
