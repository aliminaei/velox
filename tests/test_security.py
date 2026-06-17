"""Security hardening: body size limits, error leakage."""
import json

import pytest

from velox import Velox, HTTPException
from pydantic import BaseModel
from tests.client import TestClient


class Item(BaseModel):
    data: str


async def test_body_size_limit_streaming():
    app = Velox(max_body_size=100)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {"len": len(item.data)}

    c = TestClient(app)
    big = {"data": "A" * 500}
    r = await c.post("/x", json_body=big)
    assert r.status == 413
    assert r.json == {"detail": "Request body too large"}


async def test_body_size_limit_via_content_length_early_reject():
    app = Velox(max_body_size=50)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {}

    # Manually set an honest content-length that exceeds the limit.
    payload = json.dumps({"data": "B" * 200}).encode()
    c = TestClient(app)
    r = await c.post(
        "/x",
        raw_body=payload,
        headers={"content-length": str(len(payload))},
    )
    assert r.status == 413


async def test_body_under_limit_ok():
    app = Velox(max_body_size=10_000)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {"ok": True}

    c = TestClient(app)
    r = await c.post("/x", json_body={"data": "small"})
    assert r.status == 200


async def test_no_limit_when_disabled():
    app = Velox(max_body_size=None)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {"len": len(item.data)}

    c = TestClient(app)
    r = await c.post("/x", json_body={"data": "Z" * 50_000})
    assert r.status == 200 and r.json["len"] == 50_000


async def test_413_does_not_leak_for_oversized_body():
    app = Velox(max_body_size=10)

    @app.post("/x")
    async def x(item: Item) -> dict:
        return {}

    c = TestClient(app)
    r = await c.post("/x", json_body={"data": "way too big to fit"})
    # generic message, no stack trace, no echo of payload
    assert r.status == 413
    assert "data" not in r.text
    assert "Traceback" not in r.text
