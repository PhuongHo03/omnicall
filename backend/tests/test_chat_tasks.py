import unittest
from types import SimpleNamespace

from backend.tasks.chat_tasks import _with_persisted_progress


class ChatTaskProgressTestCase(unittest.TestCase):
    def test_status_publish_uses_committed_cumulative_snapshot(self) -> None:
        snapshot = {
            "type": "status",
            "turnId": "turn-1",
            "stage": "agent_planning",
            "message": "Đang hiểu câu hỏi và lập kế hoạch...",
            "progress": [
                {
                    "stage": "queued",
                    "message": "Đang chờ xử lý...",
                },
                {
                    "stage": "request_gate",
                    "message": "Đang kiểm tra yêu cầu...",
                },
                {
                    "stage": "agent_planning",
                    "message": "Đang hiểu câu hỏi và lập kế hoạch...",
                },
            ],
        }
        service = SimpleNamespace(
            record_progress=lambda **_kwargs: snapshot,
        )

        payload = _with_persisted_progress(
            service,
            turn_id="turn-1",
            event={
                "type": "status",
                "stage": "agent_planning",
                "message": "Đang hiểu câu hỏi và lập kế hoạch...",
            },
        )

        self.assertIs(payload, snapshot)
        self.assertEqual(
            [step["stage"] for step in payload["progress"]],
            ["queued", "request_gate", "agent_planning"],
        )


if __name__ == "__main__":
    unittest.main()
