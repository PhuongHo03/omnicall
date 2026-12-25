import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import delete, event

from backend.configs.database import SessionLocal, engine
from backend.controllers.meeting_controller import stream_chat_events
from backend.main import app
from backend.models.core_models import User
from backend.models.enums import MeetingStatus
from backend.models.meeting_models import Meeting, MeetingAsset
from backend.providers.cache_provider import get_json_cache_provider
from backend.providers.lock_provider import get_redis_lock_provider
from backend.services.chat_service import MeetingChatService
from backend.services.operational_log_service import get_operational_log_service
from backend.providers.queue_provider import get_processing_queue_provider
from backend.providers.storage_provider import get_object_storage_provider
from backend.transcript_rag.providers.vector_provider import (
    get_transcript_vector_provider,
)
from backend.transcript_rag.models.entities import TranscriptRAGIndex


class FakeStorageProvider:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.removed: list[str] = []

    def put_object(self, *, object_key, data, size_bytes, content_type) -> None:
        self.objects[object_key] = data.read()

    def get_object_bytes(self, *, object_key) -> bytes:
        return self.objects[object_key]

    def remove_object(self, *, object_key) -> None:
        self.removed.append(object_key)
        self.objects.pop(object_key, None)


class FakeLockProvider:
    def acquire(self, key: str, ttl_seconds: int | None = None) -> str:
        return f"lock:{key}"

    def release(self, key: str, token: str) -> None:
        return None


class FakeQueueProvider:
    def revoke_meeting_processing(self, *, meeting_ids: list[str]) -> dict:
        return {"requested": len(meeting_ids), "revoked": len(meeting_ids), "status": "requested"}


class FakeCacheProvider:
    def delete_key(self, key: str) -> None:
        return None


class FakeVectorProvider:
    def delete_meeting(self, *, meeting_id: str) -> dict:
        return {"deleted": True}


class FakeOperationalLogService:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.cleared_meeting_ids: list[str] = []

    def emit(self, **event) -> None:
        self.events.append(event)

    def clear_by_meeting(self, meeting_id: str) -> int:
        self.cleared_meeting_ids.append(meeting_id)
        before = len(self.events)
        self.events = [event for event in self.events if event.get("meeting_id") != meeting_id]
        return before - len(self.events)


class FailingVectorProvider:
    def delete_meeting(self, *, meeting_id: str) -> dict:
        raise RuntimeError("Milvus unavailable")


class FailingQueueProvider:
    def revoke_meeting_processing(self, *, meeting_ids: list[str]) -> dict:
        return {"requested": len(meeting_ids), "revoked": 0, "status": "failed", "error": "BrokerUnavailable"}


class MeetingApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.storage = FakeStorageProvider()
        self.operational_logs = FakeOperationalLogService()
        app.dependency_overrides[get_object_storage_provider] = lambda: self.storage
        app.dependency_overrides[get_redis_lock_provider] = lambda: FakeLockProvider()
        app.dependency_overrides[get_processing_queue_provider] = lambda: FakeQueueProvider()
        app.dependency_overrides[get_json_cache_provider] = lambda: FakeCacheProvider()
        app.dependency_overrides[get_transcript_vector_provider] = (
            lambda: FakeVectorProvider()
        )
        app.dependency_overrides[get_operational_log_service] = lambda: self.operational_logs
        self.client = TestClient(app)
        public_client_id = uuid4().hex
        self.email = f"meeting-{public_client_id[:8]}@test.omnicall"
        response = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": f"test-{public_client_id}"},
            json={"email": self.email, "display_name": "Meeting API User", "password": "pw"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        self.user_id = payload["account"]["user_id"]
        self.headers = {"Authorization": f"Bearer {payload['token']}"}

    def tearDown(self) -> None:
        with SessionLocal() as session:
            session.execute(delete(User).where(User.id == self.user_id))
            session.commit()
        app.dependency_overrides.clear()

    def test_meeting_create_list_get_and_upload_use_owner_scope(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting = create_response.json()
        self.assertEqual(meeting["status"], MeetingStatus.DRAFT)
        self.assertEqual(meeting["title"], meeting["id"])
        self.assertFalse(meeting["chat_available"])
        self.assertIsNone(meeting["chat_source"])
        self.assertIsNone(meeting["transcript_rag_status"])
        self.assertNotIn("language", meeting)
        self.assertNotIn("workspace_id", meeting)

        rename_response = self.client.patch(
            f"/api/meetings/{meeting['id']}",
            headers=self.headers,
            json={"title": "API schema meeting"},
        )
        self.assertEqual(rename_response.status_code, 200, rename_response.text)
        self.assertEqual(rename_response.json()["title"], "API schema meeting")

        list_response = self.client.get("/api/meetings", headers=self.headers)
        self.assertEqual(list_response.status_code, 200, list_response.text)
        self.assertEqual([item["id"] for item in list_response.json()["items"]], [meeting["id"]])

        get_response = self.client.get(f"/api/meetings/{meeting['id']}", headers=self.headers)
        self.assertEqual(get_response.status_code, 200, get_response.text)
        self.assertEqual(get_response.json()["id"], meeting["id"])
        self.assertEqual(get_response.json()["title"], "API schema meeting")

        upload_response = self.client.post(
            f"/api/meetings/{meeting['id']}/assets",
            headers={**self.headers, "Idempotency-Key": "api-upload"},
            files={"file": ("meeting.wav", b"RIFF....WAVE", "audio/wav")},
        )
        self.assertEqual(upload_response.status_code, 201, upload_response.text)
        asset = upload_response.json()
        self.assertEqual(asset["meeting_id"], meeting["id"])
        self.assertTrue(asset["object_key"].startswith(f"users/{self.user_id}/meetings/{meeting['id']}/uploads/"))

        with SessionLocal() as session:
            stored_asset = session.get(MeetingAsset, asset["id"])
            self.assertIsNotNone(stored_asset)
            self.assertEqual(stored_asset.owner_user_id, self.user_id)
            self.assertEqual(stored_asset.meeting_id, meeting["id"])

    def test_failed_json_meeting_exposes_transcript_chat_capability(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Transcript-only chat"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        with SessionLocal() as session:
            meeting = session.get(Meeting, meeting_id)
            self.assertIsNotNone(meeting)
            meeting.status = MeetingStatus.FAILED
            meeting.failure_reason = "Meeting processing failed. Please retry later."
            session.add(
                TranscriptRAGIndex(
                    meeting_id=meeting_id,
                    generation="test-generation",
                    transcript_version="transcript-rag.v1",
                    status="ready",
                    vector_status="ready",
                    chunk_count=3,
                    segment_count=12,
                )
            )
            session.commit()

        get_response = self.client.get(
            f"/api/meetings/{meeting_id}", headers=self.headers
        )
        self.assertEqual(get_response.status_code, 200, get_response.text)
        payload = get_response.json()
        self.assertEqual(payload["status"], MeetingStatus.FAILED)
        self.assertTrue(payload["chat_available"])
        self.assertEqual(payload["chat_source"], "transcript_rag")
        self.assertEqual(payload["transcript_rag_status"], "ready")

        list_response = self.client.get("/api/meetings", headers=self.headers)
        self.assertEqual(list_response.status_code, 200, list_response.text)
        listed = next(
            item
            for item in list_response.json()["items"]
            if item["id"] == meeting_id
        )
        self.assertTrue(listed["chat_available"])
        self.assertEqual(listed["chat_source"], "transcript_rag")

    def test_meeting_list_uses_the_same_number_of_queries_for_any_page_size(self) -> None:
        def queries_for_list() -> int:
            statements: list[str] = []

            def record(_conn, _cursor, statement, *_args) -> None:
                statements.append(statement)

            event.listen(engine, "before_cursor_execute", record)
            try:
                response = self.client.get("/api/meetings", headers=self.headers)
            finally:
                event.remove(engine, "before_cursor_execute", record)
            self.assertEqual(response.status_code, 200, response.text)
            self.listed = {item["id"]: item for item in response.json()["items"]}
            return len(statements)

        started = datetime.now(UTC)
        meeting_ids = []
        with SessionLocal() as session:
            for number in range(6):
                meeting = Meeting(owner_user_id=self.user_id, title=f"Meeting {number}", status=MeetingStatus.READY)
                session.add(meeting)
                session.flush()
                meeting_ids.append(meeting.id)
                for age, name in ((0, "newest.wav"), (5, "older.wav")):
                    session.add(
                        MeetingAsset(
                            owner_user_id=self.user_id,
                            meeting_id=meeting.id,
                            object_key=f"list/{meeting.id}/{name}",
                            file_name=name,
                            content_type="audio/wav",
                            size_bytes=10,
                            created_at=started - timedelta(minutes=age),
                        )
                    )
                if number == 0:
                    session.commit()
                    queries_for_one = queries_for_list()
            session.add(
                TranscriptRAGIndex(
                    meeting_id=meeting_ids[1],
                    generation="test-generation",
                    transcript_version="transcript-rag.v1",
                    status="ready",
                    vector_status="ready",
                    chunk_count=3,
                    segment_count=12,
                )
            )
            session.commit()

        self.assertEqual(queries_for_list(), queries_for_one)
        self.assertEqual(set(self.listed), set(meeting_ids))
        for meeting_id in meeting_ids:
            self.assertEqual(self.listed[meeting_id]["latest_asset"]["file_name"], "newest.wav")
            self.assertEqual(self.listed[meeting_id]["chat_available"], meeting_id == meeting_ids[1])

    def test_chat_stream_gives_its_database_connection_back(self) -> None:
        meeting_id = self.client.post("/api/meetings", headers=self.headers, json={}).json()["id"]
        events = SimpleNamespace(subscribe=lambda channel: SimpleNamespace())
        with SessionLocal() as session:
            before = engine.pool.checkedout()
            response = stream_chat_events(
                meeting_id,
                turn_id=None,
                context=SimpleNamespace(user_id=self.user_id),
                chat_service=MeetingChatService(session),
                event_provider=events,
            )
            self.assertEqual(response.media_type, "text/event-stream")
            self.assertEqual(engine.pool.checkedout(), before)

    def test_failed_meeting_without_transcript_keeps_chat_unavailable(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Failed before transcript"},
        )
        meeting_id = create_response.json()["id"]
        with SessionLocal() as session:
            meeting = session.get(Meeting, meeting_id)
            self.assertIsNotNone(meeting)
            meeting.status = MeetingStatus.FAILED
            session.commit()

        response = self.client.get(
            f"/api/meetings/{meeting_id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["chat_available"])
        self.assertIsNone(response.json()["chat_source"])

    def test_other_user_cannot_read_meeting(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Private meeting"},
        )
        meeting_id = create_response.json()["id"]

        other_client_id = uuid4().hex
        other = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": f"test-{other_client_id}"},
            json={"email": f"other-{uuid4().hex[:8]}@test.omnicall", "display_name": "Other User", "password": "pw"},
        )
        self.assertEqual(other.status_code, 201, other.text)
        other_payload = other.json()
        try:
            response = self.client.get(
                f"/api/meetings/{meeting_id}",
                headers={"Authorization": f"Bearer {other_payload['token']}"},
            )
            self.assertEqual(response.status_code, 404)
        finally:
            with SessionLocal() as session:
                session.execute(delete(User).where(User.id == other_payload["account"]["user_id"]))
                session.commit()

    def test_text_meeting_upload_is_rejected_by_voice_only_allowlist(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Voice only meeting"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        upload_response = self.client.post(
            f"/api/meetings/{meeting_id}/assets",
            headers={**self.headers, "Idempotency-Key": "text-upload"},
            files={"file": ("meeting.txt", b"00:00 Alice: Store the transcript.\n", "text/plain")},
        )

        self.assertEqual(upload_response.status_code, 400)
        self.assertEqual(upload_response.json()["code"], "unsupported_file_extension")

    def test_user_can_delete_owned_meeting(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Owned deletion"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        upload_response = self.client.post(
            f"/api/meetings/{meeting_id}/assets",
            headers={**self.headers, "Idempotency-Key": "delete-upload"},
            files={"file": ("meeting.wav", b"RIFF....WAVE", "audio/wav")},
        )
        self.assertEqual(upload_response.status_code, 201, upload_response.text)
        object_key = upload_response.json()["object_key"]

        delete_response = self.client.delete(f"/api/meetings/{meeting_id}", headers=self.headers)
        self.assertEqual(delete_response.status_code, 200, delete_response.text)
        self.assertEqual(delete_response.json(), {"id": meeting_id, "deleted": True})
        self.assertIn(object_key, self.storage.removed)

        get_response = self.client.get(f"/api/meetings/{meeting_id}", headers=self.headers)
        self.assertEqual(get_response.status_code, 404)

    def test_delete_keeps_meeting_when_vector_cleanup_fails(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Vector cleanup failure"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        app.dependency_overrides[get_transcript_vector_provider] = lambda: FailingVectorProvider()
        delete_response = self.client.delete(f"/api/meetings/{meeting_id}", headers=self.headers)

        self.assertEqual(delete_response.status_code, 503, delete_response.text)
        self.assertEqual(delete_response.json()["code"], "vector_index_unavailable")
        get_response = self.client.get(f"/api/meetings/{meeting_id}", headers=self.headers)
        self.assertEqual(get_response.status_code, 200, get_response.text)

    def test_delete_keeps_meeting_when_queue_revoke_fails(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Queue revoke failure"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        app.dependency_overrides[get_processing_queue_provider] = lambda: FailingQueueProvider()
        delete_response = self.client.delete(f"/api/meetings/{meeting_id}", headers=self.headers)

        self.assertEqual(delete_response.status_code, 503, delete_response.text)
        self.assertEqual(delete_response.json()["code"], "processing_queue_unavailable")
        get_response = self.client.get(f"/api/meetings/{meeting_id}", headers=self.headers)
        self.assertEqual(get_response.status_code, 200, get_response.text)

    def test_other_user_cannot_delete_meeting(self) -> None:
        create_response = self.client.post(
            "/api/meetings",
            headers=self.headers,
            json={"title": "Private deletion"},
        )
        self.assertEqual(create_response.status_code, 201, create_response.text)
        meeting_id = create_response.json()["id"]

        other_client_id = uuid4().hex
        other = self.client.post(
            "/api/auth/register",
            headers={"X-Forwarded-For": f"test-{other_client_id}"},
            json={"email": f"other-delete-{uuid4().hex[:8]}@test.omnicall", "display_name": "Other User", "password": "pw"},
        )
        self.assertEqual(other.status_code, 201, other.text)
        other_payload = other.json()
        try:
            response = self.client.delete(
                f"/api/meetings/{meeting_id}",
                headers={"Authorization": f"Bearer {other_payload['token']}"},
            )
            self.assertEqual(response.status_code, 404)

            owner_response = self.client.get(f"/api/meetings/{meeting_id}", headers=self.headers)
            self.assertEqual(owner_response.status_code, 200, owner_response.text)
        finally:
            with SessionLocal() as session:
                session.execute(delete(User).where(User.id == other_payload["account"]["user_id"]))
                session.commit()


if __name__ == "__main__":
    unittest.main()
