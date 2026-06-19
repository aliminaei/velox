"""velox.testing: TestClient (sync), AsyncTestClient, AsyncTestWebSocket."""
import pytest

from velox import Velox, WebSocket
from velox.testing import TestClient, AsyncTestClient, AsyncTestWebSocket


# ---- Sync TestClient --------------------------------------------------------

def test_sync_client_get():
    app = Velox()

    @app.get("/")
    async def ep() -> dict:
        return {"hello": "world"}

    client = TestClient(app)
    r = client.get("/")
    assert r.status == 200
    assert r.json == {"hello": "world"}


def test_sync_client_post_with_json():
    app = Velox()

    from pydantic import BaseModel

    class Item(BaseModel):
        name: str

    @app.post("/items")
    async def ep(item: Item) -> dict:
        return {"name": item.name}

    client = TestClient(app)
    r = client.post("/items", json_body={"name": "widget"})
    assert r.status == 200
    assert r.json["name"] == "widget"


def test_sync_client_delete():
    app = Velox()

    @app.delete("/item/{id:int}")
    async def ep(id: int) -> dict:
        return {"deleted": id}

    client = TestClient(app)
    r = client.delete("/item/5")
    assert r.status == 200
    assert r.json["deleted"] == 5


def test_sync_client_404():
    app = Velox()
    client = TestClient(app)
    r = client.get("/nope")
    assert r.status == 404


def test_sync_client_cookie_injection():
    app = Velox()
    from velox import Cookie

    @app.get("/me")
    async def ep(tok: str = Cookie()) -> dict:
        return {"tok": tok}

    client = TestClient(app, cookies={"tok": "my-token"})
    r = client.get("/me")
    assert r.status == 200
    assert r.json["tok"] == "my-token"


# ---- AsyncTestClient --------------------------------------------------------

async def test_async_client_get():
    app = Velox()

    @app.get("/ping")
    async def ep() -> dict:
        return {"pong": True}

    client = AsyncTestClient(app)
    r = await client.get("/ping")
    assert r.json == {"pong": True}


async def test_async_client_cookies():
    app = Velox()
    from velox import Cookie

    @app.get("/c")
    async def ep(tok: str = Cookie()) -> dict:
        return {"tok": tok}

    client = AsyncTestClient(app, cookies={"tok": "async-tok"})
    r = await client.get("/c")
    assert r.json["tok"] == "async-tok"


# ---- AsyncTestWebSocket -----------------------------------------------------

async def test_websocket_via_testing_module():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        text = await ws.receive_text()
        await ws.send_text(text.upper())
        await ws.close()

    client = AsyncTestClient(app)
    async with client.ws_connect("/ws") as ws:
        await ws.send_text("lower")
        reply = await ws.receive_text()
    assert reply == "LOWER"


async def test_websocket_json_via_testing_module():
    app = Velox()

    @app.websocket("/ws")
    async def ep(ws: WebSocket):
        await ws.accept()
        data = await ws.receive_json()
        await ws.send_json({"echo": data})
        await ws.close()

    async with AsyncTestClient(app).ws_connect("/ws") as ws:
        await ws.send_json({"msg": "hi"})
        reply = await ws.receive_json()
    assert reply == {"echo": {"msg": "hi"}}


# ---- ClientResponse properties ----------------------------------------------

def test_client_response_text():
    app = Velox()

    @app.get("/txt")
    async def ep():
        from velox.requests import PlainTextResponse
        return PlainTextResponse("hello text")

    client = TestClient(app)
    r = client.get("/txt")
    assert r.text == "hello text"
