"""Request ID propagation and access log middleware."""
import logging

import pytest

from velox import Velox, Request
from tests.client import TestClient


# ---- request ID ----------------------------------------------------------

async def test_request_id_generated_when_absent():
    app = Velox(request_id_header="x-request-id")

    @app.get("/")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/")
    assert "x-request-id" in r.headers
    assert len(r.headers["x-request-id"]) == 32  # uuid4 hex, no dashes


async def test_request_id_forwarded_from_incoming_header():
    app = Velox(request_id_header="x-request-id")

    @app.get("/")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/", headers={"x-request-id": "myid-1234"})
    assert r.headers["x-request-id"] == "myid-1234"


async def test_request_id_unique_per_request():
    app = Velox(request_id_header="x-request-id")

    @app.get("/")
    async def ep() -> dict:
        return {}

    c = TestClient(app)
    r1 = await c.get("/")
    r2 = await c.get("/")
    assert r1.headers["x-request-id"] != r2.headers["x-request-id"]


async def test_request_id_accessible_in_handler():
    app = Velox(request_id_header="x-request-id")
    captured = {}

    @app.get("/")
    async def ep(req: Request) -> dict:
        captured["rid"] = req.request_id
        return {}

    r = await TestClient(app).get("/")
    assert captured["rid"] == r.headers["x-request-id"]


async def test_request_id_disabled_when_none():
    app = Velox(request_id_header=None)

    @app.get("/")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/")
    assert "x-request-id" not in r.headers


async def test_request_id_custom_header_name():
    app = Velox(request_id_header="x-trace-id")

    @app.get("/")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/")
    assert "x-trace-id" in r.headers
    assert "x-request-id" not in r.headers


async def test_request_id_on_error_response():
    app = Velox(request_id_header="x-request-id")

    @app.get("/")
    async def ep() -> dict:
        from velox import HTTPException
        raise HTTPException(400, "bad")

    r = await TestClient(app).get("/")
    assert r.status == 400
    assert "x-request-id" in r.headers
    assert len(r.headers["x-request-id"]) == 32


# ---- access log ----------------------------------------------------------

async def test_access_log_emits_on_success(caplog):
    app = Velox(access_log=True)

    @app.get("/ping")
    async def ep() -> dict:
        return {"ok": True}

    with caplog.at_level(logging.INFO, logger="velox.access"):
        await TestClient(app).get("/ping")

    assert any("GET" in r.message and "/ping" in r.message and "200" in r.message
               for r in caplog.records)


async def test_access_log_emits_on_404(caplog):
    app = Velox(access_log=True)

    with caplog.at_level(logging.INFO, logger="velox.access"):
        await TestClient(app).get("/missing")

    assert any("GET" in r.message and "/missing" in r.message and "404" in r.message
               for r in caplog.records)


async def test_access_log_includes_request_id(caplog):
    app = Velox(access_log=True, request_id_header="x-request-id")

    @app.get("/")
    async def ep() -> dict:
        return {}

    with caplog.at_level(logging.INFO, logger="velox.access"):
        r = await TestClient(app).get("/")

    rid = r.headers["x-request-id"]
    assert any(rid in rec.message for rec in caplog.records)


async def test_access_log_disabled_by_default(caplog):
    app = Velox()  # access_log defaults to False

    @app.get("/")
    async def ep() -> dict:
        return {}

    with caplog.at_level(logging.INFO, logger="velox.access"):
        await TestClient(app).get("/")

    assert not any(r.name == "velox.access" for r in caplog.records)
