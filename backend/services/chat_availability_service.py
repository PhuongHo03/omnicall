from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from backend.configs.settings import Settings
from backend.models.meeting_models import Meeting
from backend.transcript_rag.models.entities import TranscriptRAGIndex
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
        return self._capability(self.transcript_rag.get_index(meeting.id))

    def evaluate_many(self, meetings: list[Meeting]) -> dict[str, MeetingChatCapability]:
        indexes = self.transcript_rag.get_indexes([meeting.id for meeting in meetings])
        return {meeting.id: self._capability(indexes.get(meeting.id)) for meeting in meetings}

    def _capability(self, index: TranscriptRAGIndex | None) -> MeetingChatCapability:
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
