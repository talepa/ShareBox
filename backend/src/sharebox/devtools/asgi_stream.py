"""An httpx transport that calls an ASGI app and streams its response as it is produced.

httpx's own ASGITransport waits for the whole response, so it can't show a stream arriving piece
by piece or a client hanging up halfway. Closing a response from this transport before the end
sends `http.disconnect` to the app and cancels it, like a server does when the client goes away.
If the app crashes after it started answering, reading raises httpx.ReadError (a dropped connection).
Tests only.
"""

import asyncio
import contextlib

import httpx


class _QueueStream(httpx.AsyncByteStream):
    def __init__(self, queue: asyncio.Queue, task: asyncio.Task, disconnected: asyncio.Event):
        self.queue, self.task, self.disconnected = queue, task, disconnected

    async def __aiter__(self):
        while True:
            item = await self.queue.get()
            if item is None:
                return
            if isinstance(item, BaseException):
                raise httpx.ReadError("connection dropped") from item
            yield item

    async def aclose(self) -> None:
        if not self.task.done():
            self.disconnected.set()
            self.task.cancel()
            with contextlib.suppress(BaseException):
                await self.task


class StreamingASGITransport(httpx.AsyncBaseTransport):
    def __init__(self, app):
        self.app = app

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = b"".join([chunk async for chunk in request.stream])  # type: ignore[union-attr]
        queue: asyncio.Queue = asyncio.Queue()
        started = asyncio.Event()
        disconnected = asyncio.Event()
        head: dict = {}
        body_sent = False

        async def receive():
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                head["status"] = message["status"]
                head["headers"] = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message.get("headers", [])]
                started.set()
            elif message["type"] == "http.response.body":
                if message.get("body"):
                    await queue.put(message["body"])
                if not message.get("more_body", False):
                    await queue.put(None)

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": request.method,
            "scheme": request.url.scheme,
            "path": request.url.path,
            "raw_path": request.url.raw_path.split(b"?")[0],
            "query_string": request.url.query,
            "root_path": "",
            "headers": [(k.lower(), v) for k, v in request.headers.raw],
            "server": (request.url.host, request.url.port or 80),
            "client": ("127.0.0.1", 50000),
        }

        async def run():
            try:
                await self.app(scope, receive, send)
            except asyncio.CancelledError:
                await queue.put(None)
                raise
            except BaseException as exc:  # crash: drop the connection
                await queue.put(exc)
                if not started.is_set():
                    raise
            else:
                await queue.put(None)

        task = asyncio.create_task(run())
        waiter = asyncio.create_task(started.wait())
        await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if not started.is_set():
            waiter.cancel()
            await task  # re-raises the app's exception
            raise httpx.RemoteProtocolError("app finished without a response")
        return httpx.Response(head["status"], headers=head["headers"], stream=_QueueStream(queue, task, disconnected))
