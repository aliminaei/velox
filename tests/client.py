"""A minimal in-process ASGI client for testing Velox apps without a server."""
from __future__ import annotations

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


class TestClient:
    """Drives a Velox app over the ASGI interface, in-process."""

    __test__ = False  # not a pytest test class

    def __init__(self, app: Any) -> None:
        self.app = app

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
    ) -> ClientResponse:
        if json_body is not ...:
            payload = json.dumps(json_body).encode()
        elif raw_body is not None:
            payload = raw_body
        else:
            payload = b""

        scope = {
            "type": "http",
            "method": method,
            "path": path,
            "query_string": query.encode(),
            "headers": [
                (k.lower().encode("latin-1"), v.encode("latin-1"))
                for k, v in (headers or {}).items()
            ],
        }

        sent: list[dict[str, Any]] = []
        state = {"sent_body": False}

        async def receive() -> dict[str, Any]:
            if state["sent_body"]:
                return {"type": "http.disconnect"}
            if chunked and len(payload) > 1:
                # deliver in two chunks to exercise the body-assembly loop
                mid = len(payload) // 2
                state["sent_body"] = True
                # send first chunk now, schedule remainder via a flag
                state["remainder"] = payload[mid:]
                return {"type": "http.request", "body": payload[:mid], "more_body": True}
            state["sent_body"] = True
            return {"type": "http.request", "body": payload, "more_body": False}

        # Patch receive to handle the chunked remainder cleanly.
        if chunked and len(payload) > 1:
            chunks = [payload[: len(payload) // 2], payload[len(payload) // 2 :]]
            idx = {"i": 0}

            async def receive() -> dict[str, Any]:  # noqa: F811
                i = idx["i"]
                if i >= len(chunks):
                    return {"type": "http.disconnect"}
                idx["i"] += 1
                return {
                    "type": "http.request",
                    "body": chunks[i],
                    "more_body": i < len(chunks) - 1,
                }

        async def send(msg: dict[str, Any]) -> None:
            sent.append(msg)

        await self.app(scope, receive, send)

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


class LifespanRunner:
    """Drives the ASGI lifespan protocol for startup/shutdown testing."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self._to_app: list[dict[str, Any]] = []
        self._from_app: list[dict[str, Any]] = []

    async def run_startup(self) -> dict[str, Any]:
        return await self._cycle("lifespan.startup")

    async def run_shutdown(self) -> dict[str, Any]:
        return await self._cycle("lifespan.shutdown")

    async def _cycle(self, msg_type: str) -> dict[str, Any]:
        inbox = [{"type": msg_type}]
        outbox: list[dict[str, Any]] = []
        done = {"stop": False}

        async def receive() -> dict[str, Any]:
            if inbox:
                return inbox.pop(0)
            # after shutdown completes, the loop returns; block-free sentinel
            done["stop"] = True
            return {"type": "lifespan.shutdown"}

        async def send(m: dict[str, Any]) -> None:
            outbox.append(m)

        # Only run a single message exchange; the app loops until shutdown.
        # We feed startup, capture its reply, then feed shutdown to exit.
        if msg_type == "lifespan.startup":
            inbox.append({"type": "lifespan.shutdown"})
        await self.app({"type": "lifespan"}, receive, send)
        return outbox[0] if outbox else {}
