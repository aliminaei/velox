"""OpenAPI security schemes and per-route security declarations."""
import pytest

from velox import Velox
from tests.client import TestClient


_BEARER_SCHEME = {
    "BearerAuth": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
    }
}

_API_KEY_SCHEME = {
    "ApiKeyAuth": {
        "type": "apiKey",
        "in": "header",
        "name": "X-API-Key",
    }
}


async def test_security_schemes_appear_in_components():
    app = Velox(security_schemes=_BEARER_SCHEME)

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert "securitySchemes" in doc["components"]
    assert "BearerAuth" in doc["components"]["securitySchemes"]
    assert doc["components"]["securitySchemes"]["BearerAuth"]["scheme"] == "bearer"


async def test_multiple_security_schemes():
    schemes = {**_BEARER_SCHEME, **_API_KEY_SCHEME}
    app = Velox(security_schemes=schemes)

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert "BearerAuth" in doc["components"]["securitySchemes"]
    assert "ApiKeyAuth" in doc["components"]["securitySchemes"]


async def test_no_security_schemes_omits_security_schemes_key():
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    # components should not be present (no schemas, no securitySchemes)
    assert "securitySchemes" not in doc.get("components", {})


async def test_per_route_security_declaration():
    app = Velox(security_schemes=_BEARER_SCHEME)

    @app.get("/protected", security=[{"BearerAuth": []}])
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/protected"]["get"]
    assert op["security"] == [{"BearerAuth": []}]


async def test_per_route_security_with_scopes():
    app = Velox(security_schemes=_BEARER_SCHEME)

    @app.get("/scoped", security=[{"BearerAuth": ["read:items", "write:items"]}])
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/scoped"]["get"]
    assert op["security"] == [{"BearerAuth": ["read:items", "write:items"]}]


async def test_route_without_security_has_no_security_key():
    app = Velox(security_schemes=_BEARER_SCHEME)

    @app.get("/public")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/public"]["get"]
    assert "security" not in op


async def test_deprecated_route_marked_in_openapi():
    app = Velox()

    @app.get("/old", deprecated=True)
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/old"]["get"]
    assert op.get("deprecated") is True


async def test_non_deprecated_route_omits_deprecated_key():
    app = Velox()

    @app.get("/new")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/new"]["get"]
    assert "deprecated" not in op


async def test_security_schemes_served_via_openapi_endpoint():
    app = Velox(security_schemes=_BEARER_SCHEME)

    @app.get("/x")
    async def ep() -> dict:
        return {}

    r = await TestClient(app).get("/openapi.json")
    assert r.status == 200
    schemes = r.json["components"]["securitySchemes"]
    assert "BearerAuth" in schemes
