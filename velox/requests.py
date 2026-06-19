"""Request and Response primitives for the ASGI layer."""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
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
        "request_id", "_cookies", "_background_tasks",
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
        self._cookies: dict[str, str] | None = None
        self._background_tasks: Any = None  # BackgroundTasks | None

    @property
    def app(self) -> Any:
        """The Velox application instance (set on the ASGI scope by Velox.__call__)."""
        return self.scope.get("app")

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

    @property
    def cookies(self) -> dict[str, str]:
        """Parse the Cookie request header into a name→value dict."""
        if self._cookies is None:
            raw = self.headers.get("cookie", "")
            result: dict[str, str] = {}
            for part in raw.split(";"):
                part = part.strip()
                if "=" in part:
                    k, _, v = part.partition("=")
                    result[k.strip()] = v.strip()
            self._cookies = result
        return self._cookies

    @property
    def session(self) -> dict[str, Any]:
        """Per-request session dict populated by SessionMiddleware."""
        return self.scope.get("session", {})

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
        self.raw_headers: dict[str, str] = headers or {}
        self._cookie_headers: list[str] = []
        if media_type:
            self.media_type = media_type
        self.body = self.render(content)

    def render(self, content: Any) -> bytes:
        if content is None:
            return b""
        if isinstance(content, (bytes, bytearray)):
            return bytes(content)
        return str(content).encode("utf-8")

    def set_cookie(
        self,
        name: str,
        value: str,
        *,
        max_age: int | None = None,
        expires: str | None = None,
        path: str = "/",
        domain: str | None = None,
        secure: bool = False,
        httponly: bool = False,
        samesite: str = "lax",
    ) -> None:
        """Append a Set-Cookie header to the response."""
        parts = [f"{name}={value}"]
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        if expires is not None:
            parts.append(f"Expires={expires}")
        if path:
            parts.append(f"Path={path}")
        if domain:
            parts.append(f"Domain={domain}")
        if secure:
            parts.append("Secure")
        if httponly:
            parts.append("HttpOnly")
        if samesite:
            parts.append(f"SameSite={samesite}")
        self._cookie_headers.append("; ".join(parts))

    def delete_cookie(
        self, name: str, path: str = "/", domain: str | None = None
    ) -> None:
        """Expire a cookie by setting Max-Age=0."""
        self.set_cookie(name, "", max_age=0, path=path, domain=domain)

    async def __call__(self, send: Any) -> None:
        headers = [
            (b"content-type", self.media_type.encode("latin-1")),
            (b"content-length", str(len(self.body)).encode("latin-1")),
        ]
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        for cv in self._cookie_headers:
            headers.append((b"set-cookie", cv.encode("latin-1")))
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


class RedirectResponse(Response):
    """HTTP redirect to a URL."""

    def __init__(
        self,
        url: str,
        status_code: int = 307,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(None, status_code=status_code, headers=headers)
        self.raw_headers["location"] = url


def _read_file_sync(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


class FileResponse(Response):
    """Serve a file from disk, reading it asynchronously via a thread."""

    def __init__(
        self,
        path: str,
        filename: str | None = None,
        media_type: str | None = None,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        # Do NOT call super().__init__() — it would call render() which expects bytes.
        self._file_path = path
        self._filename = filename
        self._media_type_override = media_type
        self.status_code = status_code
        self.raw_headers: dict[str, str] = dict(headers or {})
        self._cookie_headers: list[str] = []
        self.body = b""  # placeholder; actual body read in __call__

    def render(self, content: Any) -> bytes:  # type: ignore[override]
        return b""

    async def __call__(self, send: Any) -> None:
        path = self._file_path
        if not os.path.exists(path):
            raise HTTPException(404, "File not found")

        stat = os.stat(path)
        body = await asyncio.to_thread(_read_file_sync, path)

        media_type = self._media_type_override
        if not media_type:
            guessed, _ = mimetypes.guess_type(path)
            media_type = guessed or "application/octet-stream"

        import hashlib
        etag = hashlib.md5(f"{stat.st_mtime}{stat.st_size}".encode()).hexdigest()

        headers = [
            (b"content-type", media_type.encode("latin-1")),
            (b"content-length", str(len(body)).encode("latin-1")),
            (b"etag", f'"{etag}"'.encode("latin-1")),
        ]
        if self._filename:
            cd = f'attachment; filename="{self._filename}"'
            headers.append((b"content-disposition", cd.encode("latin-1")))
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        for cv in self._cookie_headers:
            headers.append((b"set-cookie", cv.encode("latin-1")))

        await send({"type": "http.response.start", "status": self.status_code, "headers": headers})
        await send({"type": "http.response.body", "body": body})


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
        self._cookie_headers: list[str] = []
        self.media_type = media_type
        self.body_iterator = content

    async def __call__(self, send: Any) -> None:
        headers = [(b"content-type", self.media_type.encode("latin-1"))]
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        for cv in self._cookie_headers:
            headers.append((b"set-cookie", cv.encode("latin-1")))
        await send(
            {"type": "http.response.start", "status": self.status_code, "headers": headers}
        )
        async for chunk in self.body_iterator:
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})


class ServerSentEvent:
    """A single Server-Sent Event."""

    def __init__(
        self,
        data: str | dict | Any,
        event: str | None = None,
        id: str | None = None,
        retry: int | None = None,
    ) -> None:
        self.data = data
        self.event = event
        self.id = id
        self.retry = retry

    def encode(self) -> bytes:
        lines: list[str] = []
        if self.event is not None:
            lines.append(f"event: {self.event}")
        if self.id is not None:
            lines.append(f"id: {self.id}")
        if self.retry is not None:
            lines.append(f"retry: {self.retry}")
        data_str = (
            json.dumps(self.data, separators=(",", ":"))
            if isinstance(self.data, dict)
            else str(self.data)
        )
        for line in data_str.split("\n"):
            lines.append(f"data: {line}")
        lines.append("")  # blank line to terminate the event
        return "\n".join(lines).encode("utf-8") + b"\n"


class EventSourceResponse(StreamingResponse):
    """Server-Sent Events (text/event-stream) streaming response."""

    def __init__(
        self,
        content: AsyncIterator[ServerSentEvent | str | bytes],
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        merged_headers = {"cache-control": "no-cache", **(headers or {})}
        super().__init__(
            content,
            status_code=status_code,
            headers=merged_headers,
            media_type="text/event-stream",
        )

    async def __call__(self, send: Any) -> None:
        headers = [(b"content-type", self.media_type.encode("latin-1"))]
        for k, v in self.raw_headers.items():
            headers.append((k.encode("latin-1"), v.encode("latin-1")))
        for cv in self._cookie_headers:
            headers.append((b"set-cookie", cv.encode("latin-1")))
        await send(
            {"type": "http.response.start", "status": self.status_code, "headers": headers}
        )
        async for item in self.body_iterator:
            if isinstance(item, ServerSentEvent):
                chunk = item.encode()
            elif isinstance(item, str):
                chunk = item.encode("utf-8")
            else:
                chunk = item  # type: ignore[assignment]
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})
