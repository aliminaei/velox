"""HEAD fallback, OPTIONS allow-header, and CORS support."""
import pytest

from velox import Velox, JSONResponse
from pydantic import BaseModel
from tests.client import TestClient


# ---- HEAD auto-fallback to GET -----------------------------------------

async def test_head_returns_200_for_get_route():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {"hello": "world"}

    r = await TestClient(app).head("/x")
    assert r.status == 200


async def test_head_response_body_is_empty():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {"hello": "world"}

    r = await TestClient(app).head("/x")
    assert r.body_bytes == b""


async def test_head_preserves_content_type_header():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {"a": 1}

    r = await TestClient(app).head("/x")
    assert r.content_type == "application/json"


async def test_head_on_post_only_route_returns_405():
    app = Velox()

    @app.post("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).head("/x")
    assert r.status == 405


async def test_head_on_unknown_path_returns_404():
    app = Velox()
    r = await TestClient(app).head("/nope")
    assert r.status == 404


async def test_head_on_openapi_url():
    app = Velox()
    r = await TestClient(app).head("/openapi.json")
    assert r.status == 200
    assert r.body_bytes == b""


async def test_head_on_docs_url():
    app = Velox()
    r = await TestClient(app).head("/docs")
    assert r.status == 200
    assert r.body_bytes == b""


# ---- OPTIONS allow-header ----------------------------------------------

async def test_options_returns_200_with_allow_header():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).options("/x")
    assert r.status == 200
    assert "allow" in r.headers


async def test_options_allow_header_includes_registered_methods():
    app = Velox()

    @app.get("/x")
    async def get_x() -> dict:
        return {}

    @app.post("/x")
    async def post_x() -> dict:
        return {}

    r = await TestClient(app).options("/x")
    allow = {m.strip() for m in r.headers["allow"].split(",")}
    assert "GET" in allow
    assert "POST" in allow


async def test_options_allow_header_includes_head_when_get_registered():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).options("/x")
    allow = {m.strip() for m in r.headers["allow"].split(",")}
    assert "HEAD" in allow
    assert "OPTIONS" in allow


async def test_options_on_post_only_route_excludes_head():
    app = Velox()

    @app.post("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).options("/x")
    allow = {m.strip() for m in r.headers["allow"].split(",")}
    assert "POST" in allow
    assert "HEAD" not in allow


async def test_options_on_unknown_path_returns_404():
    app = Velox()
    r = await TestClient(app).options("/nope")
    assert r.status == 404


# ---- CORS: wildcard origin ---------------------------------------------

async def test_cors_wildcard_adds_allow_origin_header():
    app = Velox(allow_origins=["*"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", headers={"origin": "https://example.com"})
    assert r.headers.get("access-control-allow-origin") == "*"


async def test_cors_wildcard_preflight_returns_cors_headers():
    app = Velox(allow_origins=["*"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).options("/x", headers={"origin": "https://example.com"})
    assert r.status == 200
    assert r.headers.get("access-control-allow-origin") == "*"
    assert "access-control-allow-methods" in r.headers
    assert "access-control-allow-headers" in r.headers
    assert "access-control-max-age" in r.headers


async def test_cors_no_origin_header_skips_cors_headers():
    app = Velox(allow_origins=["*"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x")  # no Origin header
    assert "access-control-allow-origin" not in r.headers


# ---- CORS: specific origins --------------------------------------------

async def test_cors_specific_origin_matched():
    app = Velox(allow_origins=["https://trusted.com"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", headers={"origin": "https://trusted.com"})
    assert r.headers.get("access-control-allow-origin") == "https://trusted.com"


async def test_cors_specific_origin_not_matched():
    app = Velox(allow_origins=["https://trusted.com"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", headers={"origin": "https://evil.com"})
    assert "access-control-allow-origin" not in r.headers


async def test_cors_specific_origin_adds_vary_header():
    app = Velox(allow_origins=["https://trusted.com"])

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", headers={"origin": "https://trusted.com"})
    assert r.headers.get("vary") == "Origin"


# ---- CORS: credentials -------------------------------------------------

async def test_cors_credentials_echoes_specific_origin():
    app = Velox(allow_origins=["*"], allow_credentials=True)

    @app.get("/x")
    async def x() -> dict:
        return {}

    origin = "https://example.com"
    r = await TestClient(app).get("/x", headers={"origin": origin})
    # Cannot use '*' with credentials; must echo the actual origin.
    assert r.headers.get("access-control-allow-origin") == origin
    assert r.headers.get("access-control-allow-credentials") == "true"


# ---- CORS: disabled when allow_origins is None -------------------------

async def test_no_cors_config_adds_no_cors_headers():
    app = Velox()  # allow_origins=None

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x", headers={"origin": "https://example.com"})
    assert "access-control-allow-origin" not in r.headers


# ---- CORS on error responses -------------------------------------------

async def test_cors_headers_added_to_404_response():
    app = Velox(allow_origins=["*"])
    r = await TestClient(app).get("/nope", headers={"origin": "https://example.com"})
    assert r.status == 404
    assert r.headers.get("access-control-allow-origin") == "*"


async def test_cors_headers_added_to_500_response():
    app = Velox(allow_origins=["*"])

    @app.get("/x")
    async def x() -> dict:
        raise RuntimeError("boom")

    r = await TestClient(app).get("/x", headers={"origin": "https://example.com"})
    assert r.status == 500
    assert r.headers.get("access-control-allow-origin") == "*"
