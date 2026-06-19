"""root_path: configurable docs URL prefix for reverse-proxy / sub-path mounts."""
import pytest

from velox import Velox
from tests.client import TestClient


async def _get_docs(app: Velox, path: str, root_path: str = "") -> str:
    """Fetch a docs HTML page, injecting root_path into the ASGI scope."""
    import json

    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "query_string": b"",
        "headers": [],
        "root_path": root_path,
    }
    sent: list = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return body.decode()


async def test_swagger_embeds_plain_openapi_url_without_root_path():
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    html = await _get_docs(app, "/docs")
    assert "/openapi.json" in html
    assert "/api/v1/openapi.json" not in html


async def test_swagger_embeds_prefixed_openapi_url_from_asgi_root_path():
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    html = await _get_docs(app, "/docs", root_path="/api/v1")
    assert "/api/v1/openapi.json" in html


async def test_redoc_embeds_prefixed_openapi_url_from_asgi_root_path():
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    html = await _get_docs(app, "/redoc", root_path="/api/v1")
    assert "/api/v1/openapi.json" in html


async def test_configured_root_path_used_when_no_asgi_root_path():
    app = Velox(root_path="/app")

    @app.get("/x")
    async def ep() -> dict:
        return {}

    # Scope has no root_path key — should fall back to config value.
    import json

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/docs",
        "query_string": b"",
        "headers": [],
        # no "root_path" key
    }
    sent: list = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    await app(scope, receive, send)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    html = body.decode()
    assert "/app/openapi.json" in html


async def test_asgi_root_path_takes_priority_over_config():
    app = Velox(root_path="/config-prefix")

    @app.get("/x")
    async def ep() -> dict:
        return {}

    # ASGI scope root_path should win.
    html = await _get_docs(app, "/docs", root_path="/runtime-prefix")
    assert "/runtime-prefix/openapi.json" in html
    assert "/config-prefix/openapi.json" not in html


async def test_openapi_json_still_served_at_plain_path():
    """The OpenAPI JSON endpoint is always at the plain path (no prefix matching needed)."""
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/openapi.json")
    assert r.status == 200
    assert r.json["openapi"] == "3.1.0"
