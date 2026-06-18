"""Request and Response primitives for the ASGI layer."""
from __future__ import annotations

import asyncio
import json
from http import HTTPStatus
from typing import Any, AsyncIterator
from urllib.parse import parse_qs

from .exceptions import HTTPException


class PayloadTooLarge(Exception):
    """Raised when a request body exceeds the configured maximum size."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"Request body exceeds limit of {limit} bytes")


def _check_json_depth(obj: Any, max_depth: int, depth: int = 0) -> None:
    """Recursively verify JSON nesting does not exceed max_depth."""
    if depth > max_depth:
        raise HTTPException(400, "JSON nesting too deep")
    if isinstance(obj, dict):
        for v in obj.values():
            _check_json_depth(v, max_depth, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_json_depth(item, max_depth, depth + 1)


class Request:
    """Lazily-parsed wrapper over the ASGI scope + receive channel."""

    __slots__ = (
        "scope", "_receive", "path_params", "_body", "_query",
        "max_body_size", "max_json_depth", "body_receive_timeout",
        "request_id",
    )

    def __init__(
        self,
        scope: dict[str, Any],
        receive: Any,
        max_body_size: int | None = None,
        max_json_depth: int | None = None,
        body_receive_timeout: float | None = None,
    ) -> None:
        self.scope = scope
        self._receive = receive
        self.path_params: dict[str, Any] = {}
        self._body: bytes | None = None
        self._query: dict[str, list[str]] | None = None
        self.max_body_size = max_body_size
        self.max_json_depth = max_json_depth
        self.body_receive_timeout = body_receive_timeout
        self.request_id: str = ""

    @property
    def method(self) -> str:
        return self.scope["method"]

    @property
    def path(self) -> str:
        return self.scope["path"]

    @property
    def headers(self) -> dict[str, str]:
        return {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in self.scope.get("headers", [])
        }

    @property
    def query_params(self) -> dict[str, str]:
        if self._query is None:
            raw = self.scope.get("query_string", b"").decode("latin-1")
            self._query = parse_qs(raw)
        # collapse single-value lists for ergonomics
        return {k: v[0] if len(v) == 1 else v for k, v in self._query.items()}

    async def body(self) -> bytes:
        if self._body is None:
            limit = self.max_body_size
            timeout = self.body_receive_timeout
            # Early reject using Content-Length when the client declares one.
            if limit is not None:
                cl = self.headers.get("content-length")
                if cl is not None:
                    try:
                        if int(cl) > limit:
                            raise PayloadTooLarge(limit)
                    except ValueError:
                        pass  # malformed header; fall back to streaming check
            chunks = []
            total = 0
            more = True
            while more:
                try:
                    if timeout is not None:
                        msg = await asyncio.wait_for(self._receive(), timeout=timeout)
                    else:
                        msg = await self._receive()
                except asyncio.TimeoutError:
                    raise HTTPException(408, "Request timeout reading body")
                chunk = msg.get("body", b"")
                total += len(chunk)
                if limit is not None and total > limit:
                    raise PayloadTooLarge(limit)
                chunks.append(chunk)
                more = msg.get("more_body", False)
            self._body = b"".join(chunks)
        return self._body

    async def json(self) -> Any:
        data = await self.body()
        if not data:
            return None
        parsed = json.loads(data)
        if self.max_json_depth is not None:
            _check_json_depth(parsed, self.max_json_depth)
        return parsed


class Response:
    media_type = "text/plain"

    def __init__(
        self,
        content: Any = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.raw_headers = headers or {}
        if media_type:
            self.media_type = media_type
        self.body = self.render(content)

    def render(self, content: Any) -> bytes:
        if content is None:
            return b""
        if isinstance(content, (bytes, bytearray)):
            return bytes(content)
        return str(content).encode("utf-8")

    async def __call__(self, send: Any) -> None:
        headers = [
            (b"content-type", self.media_type.encode("latin-1")),
            (b"content-length", str(len(self.body)).encode("latin-1")),
        ]
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        await send(
            {"type": "http.response.start", "status": self.status_code, "headers": headers}
        )
        await send({"type": "http.response.body", "body": self.body})


class JSONResponse(Response):
    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        if content is None:
            return b""
        return json.dumps(
            content, separators=(",", ":"), default=str, ensure_ascii=False
        ).encode("utf-8")


class HTMLResponse(Response):
    media_type = "text/html"


class PlainTextResponse(Response):
    media_type = "text/plain"


class StreamingResponse(Response):
    """Response that streams an async generator chunk-by-chunk without buffering."""

    def __init__(
        self,
        content: AsyncIterator[bytes | str],
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        media_type: str = "application/octet-stream",
    ) -> None:
        self.status_code = status_code
        self.raw_headers: dict[str, str] = headers or {}
        self.media_type = media_type
        self.body_iterator = content

    async def __call__(self, send: Any) -> None:
        headers = [(b"content-type", self.media_type.encode("latin-1"))]
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        await send(
            {"type": "http.response.start", "status": self.status_code, "headers": headers}
        )
        async for chunk in self.body_iterator:
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})
