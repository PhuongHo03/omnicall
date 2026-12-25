import json
from uuid import uuid4
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend.configs.database import get_db_session
from backend.configs.settings import get_settings
from backend.dependencies.auth import CurrentUserContext, get_current_context
from backend.dtos.meeting_dto import (
    MeetingChatAcceptedResponse,
    MeetingChatHistoryResponse,
    MeetingChatFeedbackRequest,
    MeetingChatFeedbackResponse,
    MeetingChatRequest,
    MeetingAssetResponse,
    MeetingCreateRequest,
    MeetingDetailResponse,
    MeetingListResponse,
    MeetingResponse,
    MeetingTranscriptResponse,
    MeetingUpdateRequest,
)
from backend.dtos.error_dto import DeleteResponse
from backend.providers.cache_provider import JsonCacheProvider, get_json_cache_provider
from backend.providers.chat_event_provider import ChatEventProvider, get_chat_event_provider
from backend.providers.lock_provider import RedisLockProvider, get_redis_lock_provider
from backend.providers.queue_provider import ProcessingQueueProvider, get_processing_queue_provider
from backend.providers.storage_provider import ObjectStorageProvider, get_object_storage_provider
from backend.services.chat_service import MeetingChatService
from backend.services.admin_meeting_service import AdminMeetingService
from backend.services.meeting_service import MeetingService
from backend.services.operational_log_service import OperationalLogService, get_operational_log_service
from backend.transcript_rag.providers.vector_provider import (
    TranscriptVectorProvider,
    get_transcript_vector_provider,
)
from backend.utils.exceptions import ApplicationError

router = APIRouter(prefix="/meetings", tags=["meetings"])


def get_meeting_service(
    session: Session = Depends(get_db_session),
    storage_provider: ObjectStorageProvider = Depends(get_object_storage_provider),
    queue_provider: ProcessingQueueProvider = Depends(get_processing_queue_provider),
    operational_logs: OperationalLogService = Depends(get_operational_log_service),
) -> MeetingService:
    return MeetingService(
        session,
        storage_provider,
        queue_provider,
        settings=get_settings(),
        operational_logs=operational_logs,
    )


def get_chat_service(
    session: Session = Depends(get_db_session),
    operational_logs: OperationalLogService = Depends(get_operational_log_service),
) -> MeetingChatService:
    return MeetingChatService(session, operational_logs=operational_logs)


def _get_chat_event_provider() -> ChatEventProvider:
    return get_chat_event_provider()


def get_meeting_deletion_service(
    session: Session = Depends(get_db_session),
    storage_provider: ObjectStorageProvider = Depends(get_object_storage_provider),
    transcript_vector_provider: TranscriptVectorProvider = Depends(
        get_transcript_vector_provider
    ),
    lock_provider: RedisLockProvider = Depends(get_redis_lock_provider),
    queue_provider: ProcessingQueueProvider = Depends(get_processing_queue_provider),
    cache_provider: JsonCacheProvider = Depends(get_json_cache_provider),
    operational_logs: OperationalLogService = Depends(get_operational_log_service),
) -> AdminMeetingService:
    return AdminMeetingService(
        session,
        storage_provider,
        transcript_vector_provider=transcript_vector_provider,
        lock_provider=lock_provider,
        queue_provider=queue_provider,
        cache_provider=cache_provider,
        operational_logs=operational_logs,
    )


def normalize_idempotency_key(idempotency_key: str | None, fallback: str) -> str:
    key = idempotency_key or fallback
    if len(key) > 160:
        raise ApplicationError(400, "idempotency_key_too_long", "Idempotency-Key must be 160 characters or fewer.")
    return key


@router.post("", response_model=MeetingResponse, status_code=status.HTTP_201_CREATED)
def create_meeting(
    request: MeetingCreateRequest,
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingResponse:
    return meeting_service.create_meeting(context, request)


@router.get("", response_model=MeetingListResponse)
def list_meetings(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingListResponse:
    return MeetingListResponse(items=meeting_service.list_meetings(context, limit=limit, offset=offset))


@router.get("/{meeting_id}", response_model=MeetingDetailResponse)
def get_meeting(
    meeting_id: str,
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingDetailResponse:
    return meeting_service.get_meeting(context, meeting_id)


@router.get("/{meeting_id}/transcript", response_model=MeetingTranscriptResponse)
def get_meeting_transcript(
    meeting_id: str,
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingTranscriptResponse:
    return meeting_service.get_transcript(context, meeting_id)


@router.patch("/{meeting_id}", response_model=MeetingResponse)
def update_meeting(
    meeting_id: str,
    request: MeetingUpdateRequest,
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingResponse:
    return meeting_service.update_meeting_title(context, meeting_id, request.title)


@router.delete("/{meeting_id}", response_model=DeleteResponse)
def delete_meeting(
    meeting_id: str,
    context: CurrentUserContext = Depends(get_current_context),
    deletion_service: AdminMeetingService = Depends(get_meeting_deletion_service),
) -> DeleteResponse:
    return deletion_service.delete_meeting(context, meeting_id, require_owner=True)


@router.post("/{meeting_id}/assets", response_model=MeetingAssetResponse, status_code=status.HTTP_201_CREATED)
def upload_meeting_asset(
    meeting_id: str,
    file: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingAssetResponse:
    key = normalize_idempotency_key(idempotency_key, fallback=f"upload:{uuid4()}")
    return meeting_service.upload_asset(context, meeting_id, file, key)


@router.post("/{meeting_id}/process", response_model=MeetingDetailResponse, status_code=status.HTTP_202_ACCEPTED)
def process_meeting(
    meeting_id: str,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> MeetingDetailResponse:
    key = normalize_idempotency_key(idempotency_key, fallback=f"process:{meeting_id}")
    return meeting_service.queue_processing(context, meeting_id, key)

@router.get("/{meeting_id}/assets/{asset_id}/content")
def get_meeting_asset_content(
    meeting_id: str,
    asset_id: str,
    context: CurrentUserContext = Depends(get_current_context),
    meeting_service: MeetingService = Depends(get_meeting_service),
) -> Response:
    asset_content = meeting_service.get_asset_content(context, meeting_id, asset_id)
    encoded_name = quote(asset_content.file_name)
    return Response(
        content=asset_content.data,
        media_type=asset_content.content_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{encoded_name}"},
    )


@router.post("/{meeting_id}/chat", response_model=MeetingChatAcceptedResponse)
def ask_meeting_chat(
    meeting_id: str,
    request: MeetingChatRequest,
    context: CurrentUserContext = Depends(get_current_context),
    chat_service: MeetingChatService = Depends(get_chat_service),
    event_provider: ChatEventProvider = Depends(_get_chat_event_provider),
) -> MeetingChatAcceptedResponse:
    result = chat_service.ask(context, meeting_id, request)
    event_provider.publish(
        f"chat:{meeting_id}",
        {"type": "status", "turnId": result.turn_id, "stage": "queued", "message": "Đang chờ xử lý..."},
    )
    return result


@router.get("/{meeting_id}/chat", response_model=MeetingChatHistoryResponse)
def get_meeting_chat_history(
    meeting_id: str,
    context: CurrentUserContext = Depends(get_current_context),
    chat_service: MeetingChatService = Depends(get_chat_service),
) -> MeetingChatHistoryResponse:
    return chat_service.get_history(context, meeting_id)


@router.put("/{meeting_id}/chat/messages/{message_id}/feedback", response_model=MeetingChatFeedbackResponse)
def set_meeting_chat_feedback(
    meeting_id: str,
    message_id: str,
    request: MeetingChatFeedbackRequest,
    context: CurrentUserContext = Depends(get_current_context),
    chat_service: MeetingChatService = Depends(get_chat_service),
) -> MeetingChatFeedbackResponse:
    return MeetingChatFeedbackResponse.model_validate(
        chat_service.set_feedback(
            context,
            meeting_id,
            message_id,
            request.rating,
            expected_revision=request.expected_revision,
        )
    )


@router.get("/{meeting_id}/chat/stream")
def stream_chat_events(
    meeting_id: str,
    turn_id: str | None = Query(default=None),
    context: CurrentUserContext = Depends(get_current_context),
    chat_service: MeetingChatService = Depends(get_chat_service),
    event_provider: ChatEventProvider = Depends(_get_chat_event_provider),
):
    meeting = chat_service.meetings.get_for_owner(meeting_id, context.user_id)
    if meeting is None:
        raise ApplicationError(404, "meeting_not_found", "Meeting was not found.")
    channel = f"chat:{meeting_id}"
    pubsub = event_provider.subscribe(channel)
    snapshot = chat_service.stream_snapshot(context, meeting_id, turn_id)
    # The stream stays open for minutes and needs no more queries, so give the connection back now.
    chat_service.session.close()

    def event_stream():
        try:
            yield 'event: connected\ndata: {"type": "connected", "status": "connected"}\n\n'
            if snapshot is not None:
                yield f"data: {json.dumps(snapshot, ensure_ascii=False, separators=(',', ':'))}\n\n"
            for message in pubsub.listen():
                if message["type"] != "message":
                    continue
                data = message["data"]
                if isinstance(data, bytes):
                    data = data.decode("utf-8")
                yield f"data: {data}\n\n"
        except GeneratorExit:
            pass
        finally:
            pubsub.unsubscribe(channel)
            pubsub.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
