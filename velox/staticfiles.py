"""StaticFiles ASGI app for serving a directory of files.

Mount it via ``app.mount()``::

    from velox.staticfiles import StaticFiles

    app.mount("/static", StaticFiles(directory="static"))
"""
from __future__ import annotations

import asyncio
import hashlib
import mimetypes
import os
from email.utils import formatdate
from pathlib import Path
from typing import Any


def _read_bytes(path: Path) -> bytes:
    return path.read_bytes()


class StaticFiles:
    """Serve files from a local directory over HTTP GET/HEAD.

    Args:
        directory: Path to the directory to serve.
        html: When ``True``, serve ``index.html`` for directory requests.
    """

    def __init__(self, directory: str, html: bool = False) -> None:
        self.directory = Path(directory).resolve()
        self.html = html

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return

        method = scope.get("method", "GET").upper()
        if method not in ("GET", "HEAD"):
            await self._send_simple(
                send, 405, b"Method Not Allowed",
                {"allow": "GET, HEAD", "content-type": "text/plain"},
            )
            return

        rel_path = scope.get("path", "/").lstrip("/")
        target = (self.directory / rel_path).resolve()

        # Security: reject path traversal attempts.
        try:
            target.relative_to(self.directory)
        except ValueError:
            await self._send_simple(send, 404, b"Not Found", {})
            return

        if target.is_dir():
            if self.html:
                target = target / "index.html"
            else:
                await self._send_simple(send, 404, b"Not Found", {})
                return

        if not target.exists() or not target.is_file():
            await self._send_simple(send, 404, b"Not Found", {})
            return

        stat = target.stat()
        content_type, _ = mimetypes.guess_type(str(target))
        content_type = content_type or "application/octet-stream"
        etag = hashlib.md5(f"{stat.st_mtime}{stat.st_size}".encode()).hexdigest()
        last_modified = formatdate(stat.st_mtime, usegmt=True)

        headers_dict = {
            "content-type": content_type,
            "content-length": str(stat.st_size),
            "last-modified": last_modified,
            "etag": f'"{etag}"',
        }

        raw_headers = [
            (k.encode("latin-1"), v.encode("latin-1"))
            for k, v in headers_dict.items()
        ]
        await send({"type": "http.response.start", "status": 200, "headers": raw_headers})

        if method == "HEAD":
            await send({"type": "http.response.body", "body": b""})
            return

        body = await asyncio.to_thread(_read_bytes, target)
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _send_simple(
        send: Any, status: int, body: bytes, headers: dict[str, str]
    ) -> None:
        raw = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()]
        await send({"type": "http.response.start", "status": status, "headers": raw})
        await send({"type": "http.response.body", "body": body})
