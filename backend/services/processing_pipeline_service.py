"""Transcript-only meeting processing orchestration."""

from __future__ import annotations

import logging
import time

from sqlalchemy.orm import Session

from backend.configs.settings import Settings, get_settings
from backend.models.enums import MeetingStatus
from backend.providers.lock_provider import (
    LockHeartbeat,
    ProcessingLockLostError,
    RedisLockProvider,
)
from backend.providers.transcription_provider import LocalTranscriptionProvider
from backend.repositories.meeting_repository import MeetingAssetRepository, MeetingRepository
from backend.services.operational_log_service import OperationalLogService
from backend.services.processing.failure_policy import safe_processing_failure
from backend.services.processing.observability import asset_log_context, elapsed_ms
from backend.services.processing.transcription_stage import TranscriptionStage
from backend.transcript_rag.services.indexing import TranscriptRAGIndexService

logger = logging.getLogger(__name__)


class ProcessingPipelineService:
    """Transcribe a meeting and build the sole chat index from its transcript."""

    def __init__(
        self,
        session: Session,
        lock_provider: RedisLockProvider,
        transcription_provider: LocalTranscriptionProvider,
        transcript_rag_index: TranscriptRAGIndexService | None = None,
        settings: Settings | None = None,
        operational_logs: OperationalLogService | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.lock_provider = lock_provider
        self.transcription_provider = transcription_provider
        self.meetings = MeetingRepository(session)
        self.assets = MeetingAssetRepository(session)
        self.transcript_rag_index = transcript_rag_index or TranscriptRAGIndexService(
            session,
            settings=self.settings,
        )
        self.operational_logs = operational_logs
        self.transcription_stage = TranscriptionStage(
            provider=self.transcription_provider,
            emit=self._emit,
            emit_stage_started=self._emit_stage_started,
        )

    def process_meeting(self, *, meeting_id: str) -> dict[str, str]:
        lock_key = f"lock:meeting-processing:{meeting_id}"
        lock_token = self.lock_provider.acquire(lock_key)
        if lock_token is None:
            self._emit(
                level="info",
                flow="processing",
                stage="worker_lock",
                status="skipped",
                message="Processing skipped because the meeting lock is already held.",
                meeting_id=meeting_id,
                provider="redis-lock",
            )
            return {"meeting_id": meeting_id, "status": "locked"}

        heartbeat = LockHeartbeat(
            self.lock_provider,
            key=lock_key,
            token=lock_token,
            ttl_seconds=self.settings.redis_processing_lock_ttl_seconds,
        )
        try:
            heartbeat.start()
            return self._process_with_lock(meeting_id=meeting_id, lock_heartbeat=heartbeat)
        except ProcessingLockLostError:
            self.session.rollback()
            self._emit(
                level="error",
                flow="processing",
                stage="worker_lock",
                status="aborted",
                message="Processing stopped because lock ownership could no longer be verified.",
                meeting_id=meeting_id,
                provider="redis-lock",
                error_type="ProcessingLockLost",
            )
            return {"meeting_id": meeting_id, "status": "lock_lost"}
        finally:
            heartbeat.stop()
            try:
                self.lock_provider.release(lock_key, lock_token)
            except Exception:
                logger.warning("Processing lock release failed", extra={"meeting_id": meeting_id})

    def _process_with_lock(
        self,
        *,
        meeting_id: str,
        lock_heartbeat: LockHeartbeat | None = None,
    ) -> dict[str, str]:
        self._assert_lock_owned(lock_heartbeat)
        meeting = self.meetings.get(meeting_id)
        if meeting is None:
            self._emit(
                level="error",
                flow="processing",
                stage="worker_received",
                status="failed",
                message="Worker received an unknown meeting.",
                meeting_id=meeting_id,
                provider="celery",
                error_type="MissingMeeting",
            )
            return {"meeting_id": meeting_id, "status": "missing"}
        if meeting.status == MeetingStatus.READY:
            return {"meeting_id": meeting_id, "status": "skipped"}

        asset = self.assets.get_latest_for_meeting(meeting_id)
        if asset is None:
            self.meetings.update_status(
                meeting,
                MeetingStatus.FAILED,
                "Meeting or uploaded asset was not found.",
            )
            self.session.commit()
            return {"meeting_id": meeting_id, "status": "failed"}

        self.meetings.update_status(meeting, MeetingStatus.PROCESSING)
        self.meetings.increment_attempts(meeting)
        self._assert_lock_owned(lock_heartbeat, refresh=True)
        self.session.commit()
        processing_started = time.perf_counter()
        current_stage = "transcription"
        stage_started = processing_started
        try:
            transcription = self.transcription_stage.run(meeting=meeting, asset=asset)
            self._assert_lock_owned(lock_heartbeat, refresh=True)

            current_stage = "transcript_rag_index"
            stage_started = time.perf_counter()
            metadata = self.transcript_rag_index.rebuild(
                meeting=meeting,
                segments=transcription.segments,
                language=transcription.detected_language,
            )
            if metadata.get("status") not in {"ready", "degraded"} or not metadata.get("chunkCount"):
                raise RuntimeError(metadata.get("error") or "Transcript index is not searchable.")
            self._emit(
                level="info" if metadata["status"] == "ready" else "error",
                flow="processing",
                stage=current_stage,
                status=metadata["status"],
                message="Transcript RAG index prepared.",
                workspace_id=meeting.owner_user_id,
                meeting_id=meeting.id,
                meeting_name=meeting.title,
                file=asset_log_context(asset),
                duration_ms=elapsed_ms(stage_started),
                details=metadata,
            )
            self.meetings.update_status(meeting, MeetingStatus.READY)
            self._assert_lock_owned(lock_heartbeat, refresh=True)
            self.session.commit()
            self._emit(
                level="info",
                flow="processing",
                stage="result",
                status="succeeded",
                message="Meeting transcript is ready for Agent RAG.",
                workspace_id=meeting.owner_user_id,
                meeting_id=meeting.id,
                meeting_name=meeting.title,
                file=asset_log_context(asset),
                duration_ms=elapsed_ms(processing_started),
                details={
                    "segmentCount": len(transcription.segments),
                    "chunkCount": metadata["chunkCount"],
                    "indexStatus": metadata["status"],
                },
            )
            return {"meeting_id": meeting.id, "status": "succeeded"}
        except ProcessingLockLostError:
            self.session.rollback()
            raise
        except Exception as exc:
            self.session.rollback()
            logger.exception(
                "Meeting processing failed",
                extra={"meeting_id": meeting_id, "stage": current_stage},
            )
            meeting = self.meetings.get(meeting_id)
            if meeting is None:
                return {"meeting_id": meeting_id, "status": "missing"}
            failure_code, safe_reason = safe_processing_failure(exc)
            self.meetings.update_status(meeting, MeetingStatus.FAILED, safe_reason)
            self.session.commit()
            provider, model = self._stage_model(current_stage)
            self._emit(
                level="error",
                flow="processing",
                stage=current_stage,
                status="failed",
                message=f"Meeting processing failed during {current_stage.replace('_', ' ')}.",
                workspace_id=meeting.owner_user_id,
                meeting_id=meeting.id,
                meeting_name=meeting.title,
                file=asset_log_context(asset),
                provider=provider,
                model=model,
                duration_ms=elapsed_ms(stage_started),
                details={"failureCode": failure_code, "safeReason": safe_reason},
                error_type=type(exc).__name__,
                error_message=str(exc),
            )
            return {"meeting_id": meeting.id, "status": "failed"}

    @staticmethod
    def _assert_lock_owned(
        lock_heartbeat: LockHeartbeat | None,
        *,
        refresh: bool = False,
    ) -> None:
        if lock_heartbeat is not None:
            lock_heartbeat.assert_owned(refresh=refresh)

    def _emit_stage_started(
        self,
        *,
        stage: str,
        message: str,
        meeting,
        asset,
        provider: str,
        model: str,
        details: dict | None = None,
    ) -> None:
        self._emit(
            level="info",
            flow="processing",
            stage=stage,
            status="started",
            message=message,
            workspace_id=meeting.owner_user_id,
            meeting_id=meeting.id,
            meeting_name=meeting.title,
            file=asset_log_context(asset),
            configured_provider=provider,
            configured_model=model,
            operation=stage,
            details=details or {},
        )

    def _stage_model(self, stage: str) -> tuple[str | None, str | None]:
        if stage == "transcript_rag_index":
            return (
                self.transcript_rag_index.embedding_provider.provider_name,
                self.transcript_rag_index.embedding_provider.model_name,
            )
        return (
            getattr(self.transcription_provider, "last_provider_name", self.transcription_provider.provider_name),
            getattr(self.transcription_provider, "last_provider_model", self.transcription_provider.provider_model),
        )

    def _emit(self, **event) -> None:
        if self.operational_logs is not None:
            self.operational_logs.emit(**event)
