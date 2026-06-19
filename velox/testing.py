"""Testing utilities for Velox applications.

Provides two clients:

- ``AsyncTestClient`` — async, for use in ``async def`` tests.
- ``TestClient`` — synchronous wrapper using ``asyncio.run()``.

WebSocket testing via ``AsyncTestClient.ws_connect(path)``::

    async with client.ws_connect("/ws") as ws:
        await ws.send_text("hello")
        reply = await ws.receive_text()

Backward-compat note: ``tests/client.py`` re-exports ``AsyncTestClient``
as ``TestClient`` so that all existing async test files continue to work
without modification.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any


@dataclass
class ClientResponse:
    status: int
    headers: dict[str, str]
    body_bytes: bytes
    content_type: str

    @property
    def json(self) -> Any:
        return json.loads(self.body_bytes) if self.body_bytes else None

    @property
    def text(self) -> str:
        return self.body_bytes.decode("utf-8")


class AsyncTestWebSocket:
    """Async context manager for driving a WebSocket endpoint in tests."""

    __test__ = False

    def __init__(
        self, app: Any, path: str, *, headers: dict[str, str] | None = None
    ) -> None:
        self.app = app
        self.path = path
        self.headers = headers or {}
        self._to_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._from_app: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> "AsyncTestWebSocket":
        scope: dict[str, Any] = {
            "type": "websocket",
            "path": self.path,
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in self.headers.items()
            ],
            "query_string": b"",
        }
        # Seed the receive queue with the connection event.
        await self._to_app.put({"type": "websocket.connect"})

        async def receive() -> dict[str, Any]:
            return await self._to_app.get()

        async def send(msg: dict[str, Any]) -> None:
            await self._from_app.put(msg)

        self._task = asyncio.create_task(self.app(scope, receive, send))

        # Wait for the app to accept (or reject) the connection.
        msg = await self._from_app.get()
        assert msg["type"] in ("websocket.accept", "websocket.close"), (
            f"Expected websocket.accept or websocket.close, got {msg['type']!r}"
        )
        if msg["type"] == "websocket.close":
            raise ConnectionRefusedError(f"WebSocket rejected: code={msg.get('code')}")
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self._to_app.put({"type": "websocket.disconnect", "code": 1000})
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=2.0)
            except (asyncio.TimeoutError, Exception):
                self._task.cancel()

    async def send_text(self, data: str) -> None:
        await self._to_app.put({"type": "websocket.receive", "text": data})

    async def send_bytes(self, data: bytes) -> None:
        await self._to_app.put({"type": "websocket.receive", "bytes": data})

    async def send_json(self, data: Any) -> None:
        await self.send_text(json.dumps(data))

    async def receive_text(self) -> str:
        msg = await self._from_app.get()
        if "text" in msg:
            return msg["text"]
        return msg.get("bytes", b"").decode("utf-8")

    async def receive_bytes(self) -> bytes:
        msg = await self._from_app.get()
        if "bytes" in msg:
            return msg["bytes"]
        return msg.get("text", "").encode("utf-8")

    async def receive_json(self) -> Any:
        return json.loads(await self.receive_text())


class AsyncTestClient:
    """Async in-process ASGI test client."""

    __test__ = False

    def __init__(self, app: Any, *, cookies: dict[str, str] | None = None) -> None:
        self.app = app
        self.cookies: dict[str, str] = dict(cookies or {})

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = ...,
        raw_body: bytes | None = None,
        headers: dict[str, str] | None = None,
        query: str = "",
        chunked: bool = False,
        cookies: dict[str, str] | None = None,
    ) -> ClientResponse:
        if json_body is not ...:
            payload = json.dumps(json_body).encode()
        elif raw_body is not None:
            payload = raw_body
        else:
            payload = b""

        # Merge instance-level and per-request cookies.
        all_cookies = {**self.cookies, **(cookies or {})}
        h = dict(headers or {})
        if all_cookies:
            h["cookie"] = "; ".join(f"{k}={v}" for k, v in all_cookies.items())

        scope: dict[str, Any] = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": query.encode(),
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in h.items()
            ],
        }

        sent: list[dict[str, Any]] = []

        if chunked and len(payload) > 1:
            chunks = [payload[: len(payload) // 2], payload[len(payload) // 2 :]]
            idx = {"i": 0}

            async def receive() -> dict[str, Any]:
                i = idx["i"]
                if i >= len(chunks):
                    return {"type": "http.disconnect"}
                idx["i"] += 1
                return {
                    "type": "http.request",
                    "body": chunks[i],
                    "more_body": i < len(chunks) - 1,
                }
        else:
            state = {"sent": False}

            async def receive() -> dict[str, Any]:  # type: ignore[misc]
                if state["sent"]:
                    return {"type": "http.disconnect"}
                state["sent"] = True
                return {"type": "http.request", "body": payload, "more_body": False}

        async def send_msg(msg: dict[str, Any]) -> None:
            sent.append(msg)

        await self.app(scope, receive, send_msg)

        start = next(m for m in sent if m["type"] == "http.response.start")
        body = b"".join(
            m.get("body", b"") for m in sent if m["type"] == "http.response.body"
        )
        hdrs = {
            k.decode("latin-1"): v.decode("latin-1") for k, v in start["headers"]
        }
        return ClientResponse(
            status=start["status"],
            headers=hdrs,
            body_bytes=body,
            content_type=hdrs.get("content-type", ""),
        )

    def ws_connect(
        self, path: str, *, headers: dict[str, str] | None = None
    ) -> AsyncTestWebSocket:
        """Return an async context manager for WebSocket testing."""
        return AsyncTestWebSocket(self.app, path, headers=headers)

    async def get(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("GET", path, **kw)

    async def post(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("POST", path, **kw)

    async def put(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("PUT", path, **kw)

    async def patch(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("PATCH", path, **kw)

    async def delete(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("DELETE", path, **kw)

    async def head(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("HEAD", path, **kw)

    async def options(self, path: str, **kw: Any) -> ClientResponse:
        return await self.request("OPTIONS", path, **kw)

    async def lifespan(self) -> "LifespanRunner":
        return LifespanRunner(self.app)


class TestClient:
    """Synchronous ASGI test client.  Wraps ``AsyncTestClient`` with ``asyncio.run()``.

    Suitable for non-async test functions::

        def test_hello():
            client = TestClient(app)
            r = client.get("/")
            assert r.status == 200
    """

    __test__ = False

    def __init__(self, app: Any, *, cookies: dict[str, str] | None = None) -> None:
        self.app = app
        self._async = AsyncTestClient(app, cookies=cookies)
        self.cookies: dict[str, str] = self._async.cookies

    def request(self, method: str, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.request(method, path, **kw))

    def get(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.get(path, **kw))

    def post(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.post(path, **kw))

    def put(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.put(path, **kw))

    def patch(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.patch(path, **kw))

    def delete(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.delete(path, **kw))

    def head(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.head(path, **kw))

    def options(self, path: str, **kw: Any) -> ClientResponse:
        return asyncio.run(self._async.options(path, **kw))


class LifespanRunner:
    """Drives the ASGI lifespan protocol for startup/shutdown testing."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def run_startup(self) -> dict[str, Any]:
        return await self._cycle("lifespan.startup")

    async def run_shutdown(self) -> dict[str, Any]:
        return await self._cycle("lifespan.shutdown")

    async def _cycle(self, msg_type: str) -> dict[str, Any]:
        inbox = [{"type": msg_type}]
        outbox: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            if inbox:
                return inbox.pop(0)
            return {"type": "lifespan.shutdown"}

        async def send(m: dict[str, Any]) -> None:
            outbox.append(m)

        if msg_type == "lifespan.startup":
            inbox.append({"type": "lifespan.shutdown"})
        await self.app({"type": "lifespan"}, receive, send)
        return outbox[0] if outbox else {}
