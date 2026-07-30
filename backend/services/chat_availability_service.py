from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from backend.configs.settings import Settings
from backend.models.meeting_models import Meeting
from backend.transcript_rag.repositories.transcript_repository import (
    TranscriptRAGRepository,
)


ChatSource = Literal["transcript_rag"]


@dataclass(frozen=True)
class MeetingChatCapability:
    available: bool
    source: ChatSource | None
    transcript_rag_status: str | None


class MeetingChatAvailabilityService:
    """Project chat readiness from the authoritative transcript index."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self.settings = settings
        self.transcript_rag = TranscriptRAGRepository(session)

    def evaluate(self, meeting: Meeting) -> MeetingChatCapability:
        index = self.transcript_rag.get_index(meeting.id)
        transcript_status = index.status if index is not None else None
        transcript_available = (
            self.settings.transcript_rag_chat_enabled
            and index is not None
            and index.status in {"ready", "degraded"}
            and index.chunk_count > 0
        )
        if transcript_available:
            return MeetingChatCapability(
                available=True,
                source="transcript_rag",
                transcript_rag_status=transcript_status,
            )
        return MeetingChatCapability(
            available=False,
            source=None,
            transcript_rag_status=transcript_status,
        )
