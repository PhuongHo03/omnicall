import asyncio

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class InFlightLimitMiddleware:
    """Run at most `limit` HTTP requests at once and let the rest wait their turn.

    Every request keeps one database connection while it waits for a worker thread.
    With more requests in flight than the connection pool holds, the threads all wait
    for a connection and the requests that own one never get a thread, so the API
    stops answering. Keep `limit` at or below pool size plus overflow (5 + 10).

    An event stream stays open for minutes, so it gives its place back as soon as the
    response starts. The endpoint must release its database session before streaming.
    """

    def __init__(self, app: ASGIApp, limit: int) -> None:
        self.app = app
        self._slots = asyncio.Semaphore(limit)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        await self._slots.acquire()
        holding = True

        def release() -> None:
            nonlocal holding
            if holding:
                holding = False
                self._slots.release()

        async def send_and_release_streams(message: Message) -> None:
            if message["type"] == "http.response.start":
                content_type = Headers(raw=message.get("headers", [])).get("content-type", "")
                if content_type.startswith("text/event-stream"):
                    release()
            await send(message)

        try:
            await self.app(scope, receive, send_and_release_streams)
        finally:
            release()
