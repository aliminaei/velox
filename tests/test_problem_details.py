"""RFC 7807 Problem Details error body format (application/problem+json)."""
import pytest

from velox import Velox, HTTPException, Request
from tests.client import TestClient


# ---- disabled by default -------------------------------------------------

async def test_default_errors_are_plain_json():
    app = Velox()

    @app.get("/")
    async def ep():
        raise HTTPException(404)

    r = await TestClient(app).get("/")
    assert r.status == 404
    assert r.content_type == "application/json"
    assert r.json == {"detail": "Not Found"}


# ---- enabled: structure --------------------------------------------------

async def test_problem_details_structure_on_http_exception():
    app = Velox(problem_details=True)

    @app.get("/")
    async def ep():
        raise HTTPException(404, "resource not found")

    r = await TestClient(app).get("/")
    assert r.status == 404
    assert "application/problem+json" in r.content_type
    body = r.json
    assert body["type"] == "about:blank"
    assert body["title"] == "Not Found"
    assert body["status"] == 404
    assert body["detail"] == "resource not found"
    assert body["instance"] == "/"


async def test_problem_details_403():
    app = Velox(problem_details=True)

    @app.get("/secret")
    async def ep():
        raise HTTPException(403, "forbidden")

    r = await TestClient(app).get("/secret")
    assert r.status == 403
    assert r.json["title"] == "Forbidden"
    assert r.json["status"] == 403


async def test_problem_details_422_validation_error():
    app = Velox(problem_details=True)

    @app.get("/x")
    async def ep(n: int):
        return {"n": n}

    r = await TestClient(app).get("/x")  # missing required query param
    assert r.status == 422
    assert "application/problem+json" in r.content_type
    assert r.json["type"] == "about:blank"
    assert r.json["status"] == 422


async def test_problem_details_500_internal_error():
    app = Velox(problem_details=True)

    @app.get("/boom")
    async def ep():
        raise RuntimeError("oops")

    r = await TestClient(app).get("/boom")
    assert r.status == 500
    assert "application/problem+json" in r.content_type
    assert r.json["title"] == "Internal Server Error"
    assert r.json["status"] == 500


async def test_problem_details_404_not_found():
    app = Velox(problem_details=True)
    r = await TestClient(app).get("/nope")
    assert r.status == 404
    assert r.json["title"] == "Not Found"
    assert r.json["instance"] == "/nope"


async def test_problem_details_413_payload_too_large():
    app = Velox(problem_details=True, max_body_size=5)

    @app.post("/upload")
    async def ep(req: Request):
        await req.body()
        return {}

    r = await TestClient(app).post("/upload", raw_body=b"x" * 100)
    assert r.status == 413
    assert "application/problem+json" in r.content_type
    assert r.json["status"] == 413
