import asyncio
import unittest

from backend.middlewares.in_flight_limit_middleware import InFlightLimitMiddleware


class InFlightLimitMiddlewareTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.running = 0
        self.most = 0
        self.sent: list[dict] = []

    async def _call(self, middleware, scope_type: str = "http") -> None:
        async def send(message) -> None:
            self.sent.append(message)

        await middleware({"type": scope_type}, None, send)

    async def _slow_app(self, scope, receive, send) -> None:
        self.running += 1
        self.most = max(self.most, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def test_extra_requests_wait_and_all_finish(self) -> None:
        middleware = InFlightLimitMiddleware(self._slow_app, limit=3)
        await asyncio.wait_for(asyncio.gather(*(self._call(middleware) for _ in range(20))), 5)
        self.assertEqual(self.most, 3)
        self.assertEqual(len(self.sent), 20)

    async def test_failed_request_gives_its_place_back(self) -> None:
        async def broken_app(scope, receive, send) -> None:
            raise RuntimeError("boom")

        middleware = InFlightLimitMiddleware(broken_app, limit=1)
        for _ in range(3):
            with self.assertRaises(RuntimeError):
                await asyncio.wait_for(self._call(middleware), 1)

    async def test_open_event_streams_do_not_block_other_requests(self) -> None:
        closing = asyncio.Event()

        async def app(scope, receive, send) -> None:
            stream = scope["type"] == "http" and self.running < 5
            self.running += 1
            content_type = b"text/event-stream; charset=utf-8" if stream else b"application/json"
            await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", content_type)]})
            if stream:
                await closing.wait()

        middleware = InFlightLimitMiddleware(app, limit=1)
        streams = [asyncio.create_task(self._call(middleware)) for _ in range(5)]
        await asyncio.wait_for(self._call(middleware), 1)
        closing.set()
        await asyncio.gather(*streams)

        # Closed streams must not hand back a second place.
        self.running, self.most = 0, 0
        middleware.app = self._slow_app
        await asyncio.gather(*(self._call(middleware) for _ in range(4)))
        self.assertEqual(self.most, 1)

    async def test_lifespan_is_not_counted(self) -> None:
        middleware = InFlightLimitMiddleware(self._slow_app, limit=1)
        await middleware._slots.acquire()
        await asyncio.wait_for(self._call(middleware, "lifespan"), 1)


if __name__ == "__main__":
    unittest.main()
