"""WebSocket support for Velox ASGI endpoints."""
from __future__ import annotations

import enum
import json
from typing import Any
from urllib.parse import parse_qs


class WebSocketState(enum.Enum):
    CONNECTING = 0
    CONNECTED = 1
    DISCONNECTED = 2


class WebSocketDisconnect(Exception):
    """Raised when the client disconnects from a WebSocket."""

    def __init__(self, code: int = 1000, reason: str = "") -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"WebSocket disconnected: code={code}")


class WebSocket:
    """Wraps the ASGI WebSocket scope/receive/send interface.

    Has the same key properties as ``Request`` (``path``, ``headers``,
    ``path_params``, ``query_params``) so that the parameter-resolution
    machinery in ``params.py`` works transparently for WebSocket endpoints.
    """

    def __init__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.scope = scope
        self._receive = receive
        self._send = send
        self.state = WebSocketState.CONNECTING
        self.path_params: dict[str, Any] = {}
        self._background_tasks: Any = None  # BackgroundTasks | None; kept for compat

    # ---- Request-compatible interface ----------------------------------------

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
        raw = self.scope.get("query_string", b"").decode("latin-1")
        parsed = parse_qs(raw)
        return {k: v[0] if len(v) == 1 else v for k, v in parsed.items()}

    @property
    def cookies(self) -> dict[str, str]:
        raw = self.headers.get("cookie", "")
        result: dict[str, str] = {}
        for part in raw.split(";"):
            part = part.strip()
            if "=" in part:
                k, _, v = part.partition("=")
                result[k.strip()] = v.strip()
        return result

    async def json(self) -> None:
        """Stub — WebSocket endpoints don't read a JSON body."""
        return None

    # ---- WebSocket protocol --------------------------------------------------

    async def accept(
        self,
        subprotocol: str | None = None,
        headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        """Accept the WebSocket handshake.

        Per the ASGI WebSocket spec the app must first receive the
        ``websocket.connect`` event before sending ``websocket.accept``.
        """
        # Consume the connection event placed in the receive queue by the server.
        connect = await self._receive()
        if connect.get("type") != "websocket.connect":
            raise RuntimeError(
                f"Expected websocket.connect, got {connect.get('type')!r}"
            )
        msg: dict[str, Any] = {"type": "websocket.accept"}
        if subprotocol:
            msg["subprotocol"] = subprotocol
        if headers:
            msg["headers"] = headers
        await self._send(msg)
        self.state = WebSocketState.CONNECTED

    async def send_text(self, data: str) -> None:
        await self._send({"type": "websocket.send", "text": data})

    async def send_bytes(self, data: bytes) -> None:
        await self._send({"type": "websocket.send", "bytes": data})

    async def send_json(self, data: Any) -> None:
        await self.send_text(json.dumps(data, separators=(",", ":")))

    async def receive_text(self) -> str:
        msg = await self._receive_data()
        if "text" in msg:
            return msg["text"]
        return msg.get("bytes", b"").decode("utf-8")

    async def receive_bytes(self) -> bytes:
        msg = await self._receive_data()
        if "bytes" in msg:
            return msg["bytes"]
        return msg.get("text", "").encode("utf-8")

    async def receive_json(self) -> Any:
        return json.loads(await self.receive_text())

    async def close(self, code: int = 1000, reason: str = "") -> None:
        await self._send({"type": "websocket.close", "code": code, "reason": reason})
        self.state = WebSocketState.DISCONNECTED

    # ---- Internal ------------------------------------------------------------

    async def _receive_data(self) -> dict[str, Any]:
        msg = await self._receive()
        if msg["type"] == "websocket.disconnect":
            self.state = WebSocketState.DISCONNECTED
            raise WebSocketDisconnect(msg.get("code", 1000), msg.get("reason", ""))
        return msg
