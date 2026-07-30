"""Celery entrypoint for transcript-only meeting processing."""

from backend.configs.celery_app import celery_app
from backend.configs.database import SessionLocal
from backend.providers.lock_provider import (
    ProcessingLockLostError,
    get_redis_lock_provider,
)
from backend.providers.transcription_provider import get_transcription_provider
from backend.services.operational_log_service import get_operational_log_service
from backend.services.processing_pipeline_service import ProcessingPipelineService


@celery_app.task(
    bind=True,
    name="omnicall.processing.process_meeting",
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def process_meeting(task, meeting_id: str) -> dict[str, str]:
    try:
        with SessionLocal() as session:
            service = ProcessingPipelineService(
                session=session,
                lock_provider=get_redis_lock_provider(),
                transcription_provider=get_transcription_provider(),
                operational_logs=get_operational_log_service(),
            )
            result = service.process_meeting(meeting_id=meeting_id)
    except Exception as exc:
        countdown = min(60, 2 ** (task.request.retries + 1))
        raise task.retry(exc=exc, countdown=countdown) from exc
    if result.get("status") == "lock_lost":
        countdown = min(60, 2 ** (task.request.retries + 1))
        raise task.retry(
            exc=ProcessingLockLostError("Meeting processing lock ownership was lost."),
            countdown=countdown,
        )
    return result
