"""Sync endpoints run in a thread pool and don't block the event loop."""
import asyncio
import time

import pytest

from velox import Velox, HTTPException
from tests.client import TestClient


async def test_sync_endpoint_returns_correct_result():
    app = Velox()

    @app.get("/hi")
    def ep() -> dict:
        return {"msg": "hello"}

    r = await TestClient(app).get("/hi")
    assert r.status == 200
    assert r.json == {"msg": "hello"}


async def test_sync_endpoint_with_path_param():
    app = Velox()

    @app.get("/items/{id:int}")
    def ep(id: int) -> dict:
        return {"id": id}

    r = await TestClient(app).get("/items/42")
    assert r.status == 200
    assert r.json == {"id": 42}


async def test_sync_endpoint_with_query_param():
    app = Velox()

    @app.get("/search")
    def ep(q: str) -> dict:
        return {"q": q}

    r = await TestClient(app).get("/search", query="q=hello")
    assert r.status == 200
    assert r.json == {"q": "hello"}


async def test_sync_endpoint_raises_http_exception():
    app = Velox()

    @app.get("/secret")
    def ep():
        raise HTTPException(403, "forbidden")

    r = await TestClient(app).get("/secret")
    assert r.status == 403


async def test_sync_endpoint_does_not_block_event_loop():
    """Two concurrent sync requests that each sleep should complete in ~serial time
    if blocking, or ~parallel time if properly threaded."""
    app = Velox()

    @app.get("/slow")
    def ep():
        time.sleep(0.05)
        return {"ok": True}

    start = asyncio.get_event_loop().time()
    await asyncio.gather(
        TestClient(app).get("/slow"),
        TestClient(app).get("/slow"),
    )
    elapsed = asyncio.get_event_loop().time() - start
    # If non-blocking, both run concurrently → total ≈ 0.05s, not 0.10s+.
    assert elapsed < 0.09, f"Sync endpoints appear to be blocking: {elapsed:.3f}s"


async def test_sync_post_endpoint():
    app = Velox()

    from pydantic import BaseModel

    class Item(BaseModel):
        name: str

    @app.post("/items")
    def create(item: Item) -> dict:
        return {"name": item.name.upper()}

    r = await TestClient(app).post("/items", json_body={"name": "widget"})
    assert r.status == 200
    assert r.json == {"name": "WIDGET"}
