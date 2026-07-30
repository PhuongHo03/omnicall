from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock

from backend.configs.settings import Settings
from backend.models.enums import MeetingStatus
from backend.services.processing_pipeline_service import ProcessingPipelineService


class TranscriptOnlyProcessingTestCase(unittest.TestCase):
    def test_success_is_defined_by_searchable_transcript_index(self) -> None:
        meeting = SimpleNamespace(
            id="meeting-1",
            owner_user_id="user-1",
            title="Transcript meeting",
            status=MeetingStatus.UPLOADED,
            attempts=0,
            failure_reason=None,
        )
        asset = SimpleNamespace(
            id="asset-1",
            file_name="meeting.wav",
            content_type="audio/wav",
            size_bytes=128,
            object_key="meetings/meeting.wav",
        )
        meetings = _Meetings(meeting)
        session = MagicMock()
        service = ProcessingPipelineService(
            session=session,
            lock_provider=MagicMock(),
            transcription_provider=_TranscriptionProvider(),
            transcript_rag_index=_TranscriptIndex(),
            settings=Settings(_env_file=None),
        )
        service.meetings = meetings
        service.assets = SimpleNamespace(get_latest_for_meeting=lambda _meeting_id: asset)
        service.transcription_stage = SimpleNamespace(
            run=lambda **_kwargs: SimpleNamespace(
                segments=[
                    SimpleNamespace(
                        id="segment-1",
                        speaker="Alice",
                        start_ms=0,
                        end_ms=1000,
                        text="The transcript is authoritative.",
                        confidence=0.99,
                    )
                ],
                detected_language="en",
            )
        )

        result = service._process_with_lock(meeting_id=meeting.id)

        self.assertEqual(result, {"meeting_id": meeting.id, "status": "succeeded"})
        self.assertEqual(meeting.status, MeetingStatus.READY)
        self.assertEqual(meeting.attempts, 1)
        self.assertGreaterEqual(session.commit.call_count, 2)


class _Meetings:
    def __init__(self, meeting) -> None:
        self.meeting = meeting

    def get(self, meeting_id: str):
        return self.meeting if meeting_id == self.meeting.id else None

    def update_status(self, meeting, status, failure_reason=None):
        meeting.status = status
        meeting.failure_reason = failure_reason if status == MeetingStatus.FAILED else None
        return meeting

    def increment_attempts(self, meeting):
        meeting.attempts += 1
        return meeting


class _TranscriptionProvider:
    provider_name = "test-asr"
    provider_model = "test-model"
    last_provider_name = provider_name
    last_provider_model = provider_model


class _TranscriptIndex:
    embedding_provider = SimpleNamespace(
        provider_name="test-embedding",
        model_name="test-embedding-model",
    )

    def rebuild(self, **_kwargs):
        return {
            "status": "ready",
            "chunkCount": 1,
            "segmentCount": 1,
            "generation": "generation-1",
        }


if __name__ == "__main__":
    unittest.main()
