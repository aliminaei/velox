"""DoS protection: header count, query string size, JSON depth, and body timeout."""
import asyncio
import json

import pytest

from velox import Velox
from pydantic import BaseModel
from tests.client import TestClient


class Item(BaseModel):
    data: str


async def _run_raw(app, scope, body: bytes = b"") -> int:
    """Drive one ASGI request with a fixed body; return the response status code."""
    done = {"sent": False}

    async def receive():
        if done["sent"]:
            return {"type": "http.disconnect"}
        done["sent"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    sent = []

    async def send(m):
        sent.append(m)

    await app(scope, receive, send)
    return next(m for m in sent if m["type"] == "http.response.start")["status"]


def _scope(method="GET", path="/x", headers=None, query=b""):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query,
        "headers": headers or [],
    }


# ---- header count limit ------------------------------------------------

async def test_header_count_limit_returns_431():
    app = Velox(max_header_count=5)

    @app.get("/x")
    async def x() -> dict:
        return {}

    many_headers = [(f"x-h{i}".encode(), b"v") for i in range(10)]
    status = await _run_raw(app, _scope(headers=many_headers))
    assert status == 431


async def test_header_count_within_limit_is_allowed():
    app = Velox(max_header_count=20)

    @app.get("/x")
    async def x() -> dict:
        return {"ok": True}

    r = await TestClient(app).get("/x", headers={"x-a": "1", "x-b": "2"})
    assert r.status == 200


async def test_header_limit_disabled_when_none():
    app = Velox(max_header_count=None)

    @app.get("/x")
    async def x() -> dict:
        return {}

    many_headers = [(f"x-h{i}".encode(), b"v") for i in range(200)]
    status = await _run_raw(app, _scope(headers=many_headers))
    assert status == 200


# ---- query string size limit -------------------------------------------

async def test_query_string_too_large_returns_400():
    app = Velox(max_query_string_length=50)

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", query="a=" + "Z" * 100)
    assert r.status == 400
    assert "Query string too large" in r.json["detail"]


async def test_query_string_within_limit_is_allowed():
    app = Velox(max_query_string_length=1024)

    @app.get("/x")
    async def x(q: str = "") -> dict:
        return {"q": q}

    r = await TestClient(app).get("/x", query="q=hello")
    assert r.status == 200


async def test_query_string_limit_disabled_when_none():
    app = Velox(max_query_string_length=None)

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", query="a=" + "Z" * 10_000)
    assert r.status == 200


# ---- JSON nesting depth limit ------------------------------------------

async def test_json_depth_limit_returns_400():
    app = Velox(max_json_depth=3)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {}

    # 4 levels deep — exceeds limit of 3.
    nested = {"level1": {"level2": {"level3": {"level4": "too deep"}}}}
    raw = json.dumps(nested).encode()
    status = await _run_raw(
        app,
        _scope(method="POST", headers=[(b"content-type", b"application/json")]),
        body=raw,
    )
    assert status == 400


async def test_json_depth_within_limit_is_allowed():
    app = Velox(max_json_depth=5)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {"ok": True}

    r = await TestClient(app).post("/x", json_body={"data": "hello"})
    assert r.status == 200


async def test_json_depth_limit_disabled_when_none():
    app = Velox(max_json_depth=None)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {}

    r = await TestClient(app).post("/x", json_body={"data": "hello"})
    assert r.status == 200


# ---- body read timeout -------------------------------------------------

async def test_body_receive_timeout_returns_408():
    app = Velox(body_receive_timeout=0.01)  # 10 ms

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {}

    async def slow_receive():
        await asyncio.sleep(1.0)  # far longer than 10 ms
        return {"type": "http.request", "body": b'{"data":"x"}', "more_body": False}

    sent = []

    async def send(m):
        sent.append(m)

    await app(_scope(method="POST"), slow_receive, send)
    status = next(m for m in sent if m["type"] == "http.response.start")["status"]
    assert status == 408


async def test_body_receive_no_timeout_on_fast_request():
    app = Velox(body_receive_timeout=5.0)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {"ok": True}

    r = await TestClient(app).post("/x", json_body={"data": "fast"})
    assert r.status == 200
