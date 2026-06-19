"""WebSocket endpoint tests."""
import pytest

from velox import Velox, WebSocket, WebSocketDisconnect, Depends
from velox.testing import AsyncTestClient


async def test_websocket_echo():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        msg = await ws.receive_text()
        await ws.send_text(f"echo: {msg}")
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        await ws.send_text("hello")
        reply = await ws.receive_text()
    assert reply == "echo: hello"


async def test_websocket_bytes():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        data = await ws.receive_bytes()
        await ws.send_bytes(data + b"!")
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        await ws.send_bytes(b"ping")
        reply = await ws.receive_bytes()
    assert reply == b"ping!"


async def test_websocket_json():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        data = await ws.receive_json()
        await ws.send_json({"got": data["value"]})
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        await ws.send_json({"value": 42})
        reply = await ws.receive_json()
    assert reply == {"got": 42}


async def test_websocket_path_params():
    app = Velox()

    @app.websocket("/chat/{room}")
    async def ep(ws: WebSocket, room: str):
        await ws.accept()
        await ws.send_text(f"room={room}")
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/chat/general") as ws:
        msg = await ws.receive_text()
    assert msg == "room=general"


async def test_websocket_with_dependency():
    app = Velox()

    def get_user():
        return "alice"

    @app.websocket("/ws")
    async def ep(ws: WebSocket, user: str = Depends(get_user)):
        await ws.accept()
        await ws.send_text(f"user={user}")
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        msg = await ws.receive_text()
    assert msg == "user=alice"


async def test_websocket_no_matching_route_rejects():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        await ws.close()

    with pytest.raises((ConnectionRefusedError, AssertionError)):
        async with AsyncTestClient(app).ws_connect("/no-such-path"):
            pass


async def test_websocket_disconnect_raises():
    app = Velox()
    disconnected = []

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        try:
            await ws.receive_text()
        except WebSocketDisconnect as exc:
            disconnected.append(exc.code)

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        pass  # __aexit__ sends disconnect

    assert 1000 in disconnected
