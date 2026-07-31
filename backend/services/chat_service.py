"""Durable lifecycle orchestration for Agent Transcript RAG."""

from __future__ import annotations

import time
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.configs.settings import Settings, get_settings
from backend.dependencies.auth import CurrentUserContext
from backend.dtos.chat_pipeline import ChatPipelineResult
from backend.dtos.meeting_dto import (
    MeetingChatAcceptedResponse,
    MeetingChatCitationResponse,
    MeetingChatHistoryResponse,
    MeetingChatMessageResponse,
    MeetingChatRequest,
)
from backend.models.meeting_models import ChatMessage
from backend.providers.guardrail_provider import GuardrailProvider, get_guardrail_provider, safe_guardrail_check
from backend.providers.llm import LLMProvider
from backend.repositories.chat_repository import ChatMessageRepository, ChatTurnRepository, FeedbackRevisionConflictError
from backend.repositories.meeting_repository import MeetingRepository
from backend.services.chat_availability_service import (
    MeetingChatAvailabilityService,
)
from backend.services.operational_log_service import OperationalLogService, get_operational_log_service
from backend.services.chat_output_policy import ChatOutputPolicyService
from backend.transcript_rag.controllers.pipeline_adapter import (
    TranscriptRAGPipelineAdapter,
)
from backend.transcript_rag.services.pipeline import TranscriptRAGPipeline
from backend.utils.exceptions import ApplicationError
from backend.utils.secret_redaction import redact_secrets, redact_structure


_FEEDBACK_STATES = {"grounded", "partial", "direct"}
_BLOCKED_MESSAGE = "Yêu cầu này không thể được xử lý theo chính sách an toàn."
_ERROR_MESSAGE = "Không thể tạo câu trả lời đã được xác minh lúc này. Vui lòng thử lại sau."
_GUARDRAIL_FAILURE_CATEGORIES = {"provider_error", "parse_error", "timeout", "connection_error"}
_TRUSTED_HISTORY_MAX_TURNS = 6
_PROGRESS_MESSAGES = {
    "queued": "Đang chờ xử lý...",
    "request_gate": "Đang kiểm tra yêu cầu...",
    "agent_planning": "Đang hiểu câu hỏi và lập kế hoạch...",
    "agent_tools": "Đang tìm bằng chứng...",
    "agent_synthesis": "Đang tạo câu trả lời...",
    "agent_review": "Đang kiểm tra câu trả lời...",
    "citation_validation": "Đang kiểm tra câu trả lời...",
    "output_policy": "Đang kiểm tra câu trả lời...",
    "persistence": "Đang lưu kết quả...",
}


class MeetingChatService:
    """Own turn lifecycle and persistence; delegate all RAG decisions."""

    def __init__(
        self,
        session: Session,
        llm_provider: LLMProvider | None = None,
        guardrail_provider: GuardrailProvider | None = None,
        settings: Settings | None = None,
        operational_logs: OperationalLogService | None = None,
        transcript_pipeline: TranscriptRAGPipelineAdapter | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.meetings = MeetingRepository(session)
        self.chat_messages = ChatMessageRepository(session)
        self.chat_turns = ChatTurnRepository(session)
        self.chat_availability = MeetingChatAvailabilityService(
            session, self.settings
        )
        self.guardrail_provider = guardrail_provider or get_guardrail_provider()
        self.output_policy = ChatOutputPolicyService(self.guardrail_provider, self.settings)
        self.transcript_pipeline = transcript_pipeline or TranscriptRAGPipelineAdapter(
            TranscriptRAGPipeline(
                session,
                llm_provider=llm_provider,
                settings=self.settings,
            )
        )
        self.operational_logs = operational_logs or get_operational_log_service()
        self.active_turn_id: str | None = None
        self.active_lease_token: str | None = None

    def ask(self, context: CurrentUserContext, meeting_id: str, request: MeetingChatRequest) -> MeetingChatAcceptedResponse:
        meeting = self.meetings.get_for_owner(meeting_id, context.user_id)
        if meeting is None:
            raise ApplicationError(404, "meeting_not_found", "Meeting was not found.")
        chat_capability = self.chat_availability.evaluate(meeting)
        if not chat_capability.available:
            raise ApplicationError(409, "meeting_transcript_not_ready", "Meeting transcript is not ready for chat.")
        question, secret_found = redact_secrets(request.question.strip())
        if not question:
            raise ApplicationError(400, "empty_question", "Question must not be empty.")
        self.chat_turns.lock_meeting(meeting.id)
        if self.chat_turns.active_for_meeting(meeting.id) is not None:
            raise ApplicationError(409, "chat_busy", "This meeting is already processing a question.")
        try:
            user_message = self.chat_messages.create(
                meeting_id=meeting.id,
                role="user",
                content=question,
                metadata={
                    "secretRedacted": secret_found,
                    "languageMode": "auto",
                },
            )
            turn = self.chat_turns.create_queued(meeting_id=meeting.id, user_message_id=user_message.id)
            user_message.metadata_json = {
                "turnId": turn.id,
                "secretRedacted": secret_found,
                "languageMode": "auto",
                "chatProgress": _progress_snapshot(
                    _progress_event(turn.id, "queued"),
                    [],
                ),
            }
            meeting.pending_chat_status = "queued"
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ApplicationError(409, "chat_busy", "This meeting is already processing a question.") from exc
        from backend.tasks.chat_tasks import generate_chat_answer

        try:
            generate_chat_answer.delay(turn_id=turn.id)
        except Exception:
            # Reconciliation republishes the durable queued turn.
            pass
        return MeetingChatAcceptedResponse(turn_id=turn.id)

    def generate_answer(
        self,
        *,
        turn_id: str | None = None,
        meeting_id: str | None = None,
        user_id: str | None = None,
        question: str | None = None,
        user_message_id: str | None = None,
        event_callback: Any = None,
        **_unused: Any,
    ) -> dict[str, str]:
        turn = self._resolve_turn(turn_id, meeting_id, user_message_id, question)
        if turn is None:
            return {"status": "error", "error": "chat_turn_not_found"}
        if turn.status not in {"queued", "started"}:
            return {"status": "succeeded", "terminal": turn.status}
        if turn.status == "started":
            return {"status": "processing", "terminal": "started"}
        meeting = self.meetings.get(turn.meeting_id)
        user_message = self.chat_messages.get_by_id(turn.user_message_id)
        if meeting is None or user_message is None or (user_id and meeting.owner_user_id != user_id):
            self.chat_turns.mark_terminal(turn, status="error", assistant_message_id=None, error="invalid_persisted_turn")
            self.session.commit()
            return {"status": "error", "error": "invalid_chat_turn"}
        existing = self.chat_messages.get_response_for_user_message(meeting_id=meeting.id, user_message_id=user_message.id)
        if existing is not None:
            terminal = _turn_status((existing.metadata_json or {}).get("evidenceState"))
            self.chat_turns.mark_terminal(turn, status=terminal, assistant_message_id=existing.id)
            meeting.pending_chat_status = None
            self.session.commit()
            return {"status": "succeeded", "terminal": terminal}

        self.chat_turns.mark_started(turn, lease_seconds=self.settings.chat_turn_lease_seconds)
        self.active_turn_id = turn.id
        self.active_lease_token = turn.lease_token
        meeting.pending_chat_status = "started"
        self.session.commit()
        def report(stage: str, details: dict[str, Any] | None = None) -> None:
            if event_callback:
                event_callback(_progress_event(turn.id, stage, details=details))

        report("request_gate")
        input_guardrail = safe_guardrail_check(
            self.guardrail_provider,
            kind="chat_input",
            text=user_message.content,
            metadata={"meetingId": meeting.id, "turnId": turn.id},
            strict_mode=True,
        )
        user_message.metadata_json = {
            **(user_message.metadata_json or {}),
            "guardrail": input_guardrail.to_metadata(),
        }
        self.session.commit()
        if _guardrail_failed(input_guardrail):
            return self._persist_result(turn, meeting, user_message, ChatPipelineResult(
                _ERROR_MESSAGE,
                "error",
                "control",
                pipeline_trace={"version": 1, "contract": "transcript-agent.v1", "stages": [
                    {"stage": "request_gate", "status": "failed", "durationMs": input_guardrail.latency_ms, "provider": input_guardrail.provider, "model": input_guardrail.model, "details": _guardrail_trace_details(input_guardrail)}
                ]},
                terminal_status="error",
                answer_quality="insufficient",
            ), event_callback)
        if input_guardrail.action == "blocked":
            return self._persist_result(turn, meeting, user_message, ChatPipelineResult(
                _BLOCKED_MESSAGE,
                "blocked",
                "control",
                pipeline_trace={"version": 1, "contract": "transcript-agent.v1", "stages": [
                    {"stage": "request_gate", "status": "blocked", "durationMs": input_guardrail.latency_ms, "provider": input_guardrail.provider, "model": input_guardrail.model, "details": _guardrail_trace_details(input_guardrail)}
                ]},
                terminal_status="blocked",
                answer_quality="insufficient",
            ), event_callback)

        # Input policy has its own bounded budget. The RAG turn budget starts
        # only after that gate succeeds; the durable lease covers both.
        turn_deadline = time.monotonic() + self.settings.chat_turn_timeout_seconds
        history = self.chat_messages.list_completed_before(
            meeting_id=meeting.id,
            before_message_id=user_message.id,
            limit=_TRUSTED_HISTORY_MAX_TURNS,
        )
        if not self.transcript_pipeline.is_available(
            meeting_id=meeting.id,
            owner_user_id=meeting.owner_user_id,
        ):
            return self._persist_result(
                turn,
                meeting,
                user_message,
                ChatPipelineResult(
                    _ERROR_MESSAGE,
                    "error",
                    "control",
                    terminal_status="error",
                    answer_quality="insufficient",
                ),
                event_callback,
            )
        result = self.transcript_pipeline.run(
            meeting_id=meeting.id,
            owner_user_id=meeting.owner_user_id,
            question=user_message.content,
            history=history,
            language_hint=None,
            deadline_monotonic=turn_deadline,
            stage_callback=report,
        )
        result = _with_input_guardrail_trace(result, input_guardrail)
        if result.answer_origin_kind in {"llm_synthesis", "extractive_fallback"}:
            if time.monotonic() >= turn_deadline:
                result = ChatPipelineResult(_ERROR_MESSAGE, "error", "control", pipeline_trace=result.pipeline_trace, terminal_status="error", answer_quality="insufficient")
                return self._persist_result(turn, meeting, user_message, result, event_callback)
            report("output_policy")
            output_guardrail = self.output_policy.verify(result, meeting_id=meeting.id, turn_id=turn.id)
            if _guardrail_failed(output_guardrail):
                stages = [stage for stage in result.pipeline_trace.get("stages", []) if stage.get("stage") != "output_policy"]
                stages.append({"stage": "output_policy", "status": "failed", "durationMs": output_guardrail.latency_ms, "provider": output_guardrail.provider, "model": output_guardrail.model, "details": _guardrail_trace_details(output_guardrail)})
                result = ChatPipelineResult(_ERROR_MESSAGE, "error", "control", pipeline_trace={**result.pipeline_trace, "stages": stages}, terminal_status="error", answer_quality="insufficient")
            elif output_guardrail.action == "blocked":
                stages = [stage for stage in result.pipeline_trace.get("stages", []) if stage.get("stage") != "output_policy"]
                stages.append({"stage": "output_policy", "status": "blocked", "durationMs": output_guardrail.latency_ms, "provider": output_guardrail.provider, "model": output_guardrail.model, "details": _guardrail_trace_details(output_guardrail)})
                result = ChatPipelineResult(_BLOCKED_MESSAGE, "blocked", "control", pipeline_trace={**result.pipeline_trace, "stages": stages}, terminal_status="blocked", answer_quality="insufficient")
            else:
                stages = [stage for stage in result.pipeline_trace.get("stages", []) if stage.get("stage") != "output_policy"]
                stages.append({"stage": "output_policy", "status": "succeeded", "durationMs": output_guardrail.latency_ms, "provider": output_guardrail.provider, "model": output_guardrail.model, "details": _guardrail_trace_details(output_guardrail)})
                result = ChatPipelineResult(**{**result.__dict__, "pipeline_trace": {**result.pipeline_trace, "stages": stages}})
        return self._persist_result(turn, meeting, user_message, result, event_callback)

    def save_error_response(
        self,
        *,
        meeting_id: str,
        user_message_id: str,
        turn_id: str | None = None,
        expected_lease_token: str | None = None,
    ) -> None:
        turn = self.chat_turns.get(turn_id, for_update=True) if turn_id else self.chat_turns.get_by_user_message(user_message_id)
        meeting = self.meetings.get(meeting_id)
        user_message = self.chat_messages.get_by_id(user_message_id)
        if turn is None or meeting is None or user_message is None or turn.status not in {"queued", "started"}:
            return
        if turn.status == "queued":
            self.chat_turns.mark_started(turn, lease_seconds=self.settings.chat_turn_lease_seconds)
        token = expected_lease_token or turn.lease_token
        self.active_lease_token = token
        self._persist_result(turn, meeting, user_message, ChatPipelineResult(_ERROR_MESSAGE, "error", "control", terminal_status="error", answer_quality="insufficient"), None)

    def get_history(self, context: CurrentUserContext, meeting_id: str) -> MeetingChatHistoryResponse:
        meeting = self.meetings.get_for_owner(meeting_id, context.user_id)
        if meeting is None:
            raise ApplicationError(404, "meeting_not_found", "Meeting was not found.")
        messages = self.chat_messages.list_for_meeting(meeting_id=meeting.id)
        feedback = self.chat_messages.feedback_by_message_ids([message.id for message in messages])
        return MeetingChatHistoryResponse(
            meeting_id=meeting.id,
            title=meeting.title,
            messages=[_message_response(message, feedback.get(message.id)) for message in messages],
        )

    def record_progress(
        self,
        *,
        turn_id: str,
        event: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Persist and return cumulative turn progress for SSE delivery."""
        turn = self.chat_turns.get(turn_id)
        if turn is None or event.get("type") != "status":
            return None
        user_message = self.chat_messages.get_by_id(turn.user_message_id)
        if user_message is None:
            return None
        metadata = user_message.metadata_json or {}
        previous = metadata.get("chatProgress")
        previous_progress = previous.get("progress") if isinstance(previous, dict) else None
        snapshot = _progress_snapshot(
            event,
            previous_progress if isinstance(previous_progress, list) else [],
        )
        user_message.metadata_json = {
            **metadata,
            "chatProgress": snapshot,
        }
        self.session.commit()
        return snapshot

    def stream_snapshot(self, context: CurrentUserContext, meeting_id: str, turn_id: str | None) -> dict[str, Any] | None:
        """Return the durable latest event after ownership and turn checks."""
        meeting = self.meetings.get_for_owner(meeting_id, context.user_id)
        if meeting is None:
            raise ApplicationError(404, "meeting_not_found", "Meeting was not found.")
        turn = self.chat_turns.get(turn_id) if turn_id else self.chat_turns.active_for_meeting(meeting_id)
        if turn is None or turn.meeting_id != meeting_id:
            return None
        if turn.status in {"completed", "blocked", "error"} and turn.assistant_message_id:
            assistant = self.chat_messages.get_by_id(turn.assistant_message_id)
            if assistant is not None:
                event_type = "done" if turn.status == "completed" else turn.status
                message = _message_response(assistant).model_dump(mode="json")
                return {
                    "type": event_type,
                    "turnId": turn.id,
                    "answer": assistant.content,
                    "message": assistant.content,
                    "assistantMessage": message,
                }
        user_message = self.chat_messages.get_by_id(turn.user_message_id)
        progress = (user_message.metadata_json or {}).get("chatProgress") if user_message else None
        return progress if isinstance(progress, dict) and progress.get("turnId") == turn.id else _progress_event(turn.id, turn.status)

    def set_feedback(
        self,
        context: CurrentUserContext,
        meeting_id: str,
        message_id: str,
        rating: str,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        meeting = self.meetings.get_for_owner(meeting_id, context.user_id)
        message = self.chat_messages.get_by_id(message_id)
        if meeting is None or message is None or message.meeting_id != meeting_id or message.role != "assistant":
            raise ApplicationError(404, "chat_message_not_found", "Assistant message was not found.")
        if (message.metadata_json or {}).get("evidenceState") not in _FEEDBACK_STATES:
            raise ApplicationError(409, "feedback_not_allowed", "Feedback is not available for this answer.")
        try:
            feedback = self.chat_messages.upsert_feedback(
                message=message,
                user_id=context.user_id,
                rating=rating,
                expected_revision=expected_revision,
            )
        except FeedbackRevisionConflictError as exc:
            raise ApplicationError(409, "feedback_revision_conflict", "Feedback changed in another request. Refresh and try again.") from exc
        self.session.commit()
        return {
            "message_id": message.id,
            "rating": rating,
            "revision": feedback.revision,
            "memory_status": "disabled",
            "cache_action": "disabled",
        }

    def _resolve_turn(self, turn_id: str | None, meeting_id: str | None, user_message_id: str | None, question: str | None):
        if turn_id:
            return self.chat_turns.get(turn_id, for_update=True)
        if user_message_id:
            existing = self.chat_turns.get_by_user_message(user_message_id)
            if existing:
                return existing
            if meeting_id:
                try:
                    return self.chat_turns.create_queued(meeting_id=meeting_id, user_message_id=user_message_id)
                except IntegrityError:
                    self.session.rollback()
                    return self.chat_turns.get_by_user_message(user_message_id)
        if meeting_id and question:
            redacted, found = redact_secrets(question)
            message = self.chat_messages.create(meeting_id=meeting_id, role="user", content=redacted, metadata={"secretRedacted": found})
            return self.chat_turns.create_queued(meeting_id=meeting_id, user_message_id=message.id)
        return None

    def _persist_result(self, turn, meeting, user_message, result: ChatPipelineResult, event_callback: Any) -> dict[str, str]:
        persistence_started = time.perf_counter()
        expected_lease_token = self.active_lease_token or turn.lease_token
        if event_callback:
            lease_refreshed = self.chat_turns.refresh_lease(
                turn,
                lease_seconds=self.settings.chat_turn_lease_seconds,
                expected_lease_token=expected_lease_token,
            )
            if not lease_refreshed:
                self.session.rollback()
                return {"status": "processing"}
            event_callback(_progress_event(turn.id, "persistence"))
        owned = self.chat_turns.claim_for_terminal(
            turn,
            expected_lease_token=expected_lease_token,
        )
        if owned is None:
            self.session.rollback()
            return {"status": "processing"}
        terminal = result.terminal_status if result.terminal_status in {"completed", "blocked", "error"} else "completed"
        answer_quality = _effective_answer_quality(
            result.answer_quality,
            evidence_state=result.evidence_state,
            terminal_status=terminal,
        )
        trace = redact_structure(result.pipeline_trace)
        persistence_stage = {
            "stage": "persistence",
            "status": "succeeded",
            "durationMs": round(
                (time.perf_counter() - persistence_started) * 1000
            ),
            "provider": None,
            "model": None,
            "details": {},
        }
        if isinstance(trace, dict):
            trace = {
                **trace,
                "stages": [
                    *(
                        trace.get("stages", [])
                        if isinstance(trace.get("stages"), list)
                        else []
                    ),
                    persistence_stage,
                ],
            }
        assistant = self.chat_messages.create(
            meeting_id=meeting.id,
            role="assistant",
            content=result.answer,
            retrieved_chunk_ids=list(result.retrieved_chunk_ids),
            citations=list(result.citations),
            metadata={
                "evidenceState": result.evidence_state,
                "answerOriginKind": result.answer_origin_kind,
                "answerQuality": answer_quality,
                "provider": result.provider,
                "model": result.model,
                "userMessageId": user_message.id,
                "turnId": turn.id,
                "pipelineTrace": trace,
                "queryGraph": redact_structure(result.query_graph) if result.query_graph else None,
                **({"errorCode": result.error_code} if result.error_code else {}),
            },
        )
        self.chat_turns.mark_terminal(
            owned,
            status=terminal,
            assistant_message_id=assistant.id,
            error=(result.error_code or result.evidence_state) if terminal == "error" else None,
        )
        meeting.pending_chat_status = None
        self.session.commit()
        self._emit_pipeline_trace(meeting, turn, trace)
        self._emit_terminal_outcome(
            meeting,
            turn,
            result,
            terminal=terminal,
            trace=trace,
        )
        if event_callback:
            event_type = "done" if terminal == "completed" else terminal
            event_callback({
                "type": event_type,
                "turnId": turn.id,
                "answer": result.answer,
                "message": result.answer,
                "assistantMessage": _message_response(assistant).model_dump(mode="json"),
            })
        return {"status": "succeeded" if terminal != "error" else "error", "terminal": terminal}

    def _emit_pipeline_trace(self, meeting, turn, trace: dict[str, Any]) -> None:
        if not isinstance(trace, dict):
            return
        for stage in trace.get("stages", []):
            if not isinstance(stage, dict):
                continue
            status = str(stage.get("status") or "unknown")
            provenance = _trace_event_provenance(stage)
            self.operational_logs.emit(
                level=(
                    "error"
                    if status == "failed"
                    else "warning"
                    if status == "blocked"
                    else "info"
                ),
                flow="rag",
                stage=str(stage.get("stage") or "unknown"),
                status=status,
                message=f"Transcript Agent stage {stage.get('stage') or 'unknown'} {status}.",
                workspace_id=meeting.owner_user_id,
                meeting_id=meeting.id,
                meeting_name=meeting.title,
                chat={"turnId": turn.id},
                provider=provenance["provider"],
                model=provenance["model"],
                executor_type=provenance["executor_type"],
                resource=provenance["resource"],
                version=provenance["version"],
                duration_ms=stage.get("durationMs") if isinstance(stage.get("durationMs"), int) else None,
                details=stage.get("details") if isinstance(stage.get("details"), dict) else {},
            )

    def _emit_terminal_outcome(
        self,
        meeting,
        turn,
        result: ChatPipelineResult,
        *,
        terminal: str,
        trace: dict[str, Any],
    ) -> None:
        if terminal != "error" or result.error_code is None:
            return
        details: dict[str, Any] = {
            "turnId": turn.id,
            "evidenceState": result.evidence_state,
            "terminalStatus": terminal,
        }
        failed_stage = next(
            (
                stage
                for stage in reversed(trace.get("stages", []))
                if isinstance(stage, dict) and stage.get("status") == "failed"
            ),
            None,
        )
        if failed_stage is not None:
            details["failedStage"] = str(failed_stage.get("stage") or "unknown")
            failure_details = failed_stage.get("details")
            if isinstance(failure_details, dict):
                for key in ("errorCode", "validationErrors", "attempts"):
                    if key in failure_details:
                        details[key] = failure_details[key]
        self.operational_logs.emit(
            level="error",
            flow="rag",
            stage="answer_outcome",
            status="error",
            message="Transcript Agent answer generation failed.",
            workspace_id=meeting.owner_user_id,
            meeting_id=meeting.id,
            meeting_name=meeting.title,
            chat={"turnId": turn.id},
            executor_type="pipeline",
            resource="chat-turn-lifecycle",
            operation="persist_error_outcome",
            version=(
                str(trace.get("contract"))
                if isinstance(trace.get("contract"), str)
                else None
            ),
            details=details,
            error_type=result.error_code,
            error_message=result.answer,
        )


def _with_input_guardrail_trace(
    result: ChatPipelineResult,
    guardrail,
) -> ChatPipelineResult:
    """Attach the completed input policy check to the pipeline-owned request gate."""

    trace = result.pipeline_trace if isinstance(result.pipeline_trace, dict) else {}
    stages = list(trace.get("stages", []))
    guardrail_details = _guardrail_trace_details(guardrail)
    attached = False
    normalized: list[dict[str, Any]] = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        if not attached and stage.get("stage") == "request_gate":
            details = stage.get("details") if isinstance(stage.get("details"), dict) else {}
            normalized.append(
                {
                    **stage,
                    "durationMs": guardrail.latency_ms,
                    "provider": guardrail.provider,
                    "model": guardrail.model,
                    "details": {**details, **guardrail_details},
                }
            )
            attached = True
        else:
            normalized.append(stage)
    if not attached:
        normalized.insert(
            0,
            {
                "stage": "request_gate",
                "status": "succeeded",
                "durationMs": guardrail.latency_ms,
                "provider": guardrail.provider,
                "model": guardrail.model,
                "details": guardrail_details,
            },
        )
    return ChatPipelineResult(
        **{
            **result.__dict__,
            "pipeline_trace": {**trace, "stages": normalized},
        }
    )


def _guardrail_trace_details(guardrail) -> dict[str, Any]:
    return {
        "guardrailAction": guardrail.action,
        "categories": list(guardrail.categories),
        "confidence": guardrail.confidence,
        "promptVersion": guardrail.prompt_version,
    }


def _trace_event_provenance(stage: dict[str, Any]) -> dict[str, Any]:
    """Convert one Agent trace stage into typed operational provenance."""

    name = str(stage.get("stage") or "")
    provider = stage.get("provider") if isinstance(stage.get("provider"), str) else None
    model = stage.get("model") if isinstance(stage.get("model"), str) else None
    details = stage.get("details") if isinstance(stage.get("details"), dict) else {}
    version = details.get("promptVersion") if isinstance(details.get("promptVersion"), str) else None
    resource = None

    if name in {"request_gate", "output_policy"}:
        if provider == "rule-based":
            executor_type = "rule"
            resource, model = model, None
        else:
            executor_type = "guardrail"
    elif name in {"agent_planning", "agent_synthesis", "agent_review"}:
        if provider == "deterministic":
            executor_type = "local"
            resource, model = model or f"{name}-policy", None
        else:
            executor_type = "llm"
    elif name == "agent_tools":
        executor_type = "tool"
    elif name == "citation_validation":
        executor_type = "local"
        resource = "citation-validator"
    else:
        executor_type = "pipeline"

    return {
        "provider": provider,
        "model": model,
        "executor_type": executor_type,
        "resource": resource,
        "version": version,
    }


def _turn_status(evidence_state: Any) -> str:
    return evidence_state if evidence_state in {"blocked", "error"} else "completed"


def _effective_answer_quality(
    answer_quality: str,
    *,
    evidence_state: str,
    terminal_status: str,
) -> str:
    if terminal_status in {"error", "blocked"} or evidence_state in {
        "error",
        "blocked",
        "not_enough_evidence",
    }:
        return "insufficient"
    return answer_quality


def _progress_event(
    turn_id: str,
    stage: str,
    *,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": "status",
        "turnId": turn_id,
        "stage": stage,
        "message": _PROGRESS_MESSAGES.get(stage, "Đang xử lý..."),
    }
    if details:
        event["details"] = redact_structure(details)
    return event


def _progress_snapshot(
    event: dict[str, Any],
    previous: list[Any],
) -> dict[str, Any]:
    stage = event.get("stage")
    if event.get("type") != "status" or not isinstance(stage, str):
        return event
    step = {
        key: event[key]
        for key in ("stage", "message", "details")
        if key in event
    }
    progress = [
        item
        for item in previous[-15:]
        if isinstance(item, dict) and isinstance(item.get("stage"), str)
    ]
    if progress and progress[-1].get("stage") == stage:
        progress[-1] = step
    else:
        progress.append(step)
    return {**event, "progress": progress[-16:]}


def _guardrail_failed(result) -> bool:
    return bool(_GUARDRAIL_FAILURE_CATEGORIES.intersection(result.categories))


def _public_metadata(message: ChatMessage) -> dict[str, Any]:
    internal = message.metadata_json or {}
    result = {
        key: internal[key]
        for key in (
            "evidenceState",
            "answerOriginKind",
            "answerQuality",
            "provider",
            "model",
            "pipelineTrace",
        )
        if key in internal
    }
    result["feedbackEligible"] = message.role == "assistant" and internal.get("evidenceState") in _FEEDBACK_STATES
    return redact_structure(result)


def _message_response(message: ChatMessage, feedback=None) -> MeetingChatMessageResponse:
    citations = [MeetingChatCitationResponse(**item) for item in (message.citations or []) if isinstance(item, dict) and item.get("citation_id")]
    return MeetingChatMessageResponse(
        id=message.id,
        role=message.role,
        content=message.content,
        retrieved_chunk_ids=list(message.retrieved_chunk_ids or []),
        citations=citations,
        metadata=_public_metadata(message),
        feedback_rating=feedback.rating if feedback is not None and feedback.rating in {"up", "down"} else None,
        feedback_revision=feedback.revision if feedback is not None else None,
        created_at=message.created_at,
    )
