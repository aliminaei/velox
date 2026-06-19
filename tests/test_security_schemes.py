"""Security scheme extractors and auto-registration in OpenAPI."""
import base64

import pytest

from velox import (
    Velox, Depends,
    OAuth2PasswordBearer, APIKeyHeader, APIKeyQuery,
    HTTPBearer, HTTPBasic, HTTPBasicCredentials,
)
from tests.client import TestClient


# ---- OAuth2PasswordBearer ---------------------------------------------------

async def test_oauth2_password_bearer_extracts_token():
    oauth2 = OAuth2PasswordBearer(tokenUrl="/token")
    app = Velox()

    @app.get("/me")
    async def me(token: str = Depends(oauth2)) -> dict:
        return {"token": token}

    r = await TestClient(app).get("/me", headers={"authorization": "Bearer mytoken"})
    assert r.status == 200
    assert r.json == {"token": "mytoken"}


async def test_oauth2_missing_token_returns_401():
    oauth2 = OAuth2PasswordBearer(tokenUrl="/token")
    app = Velox()

    @app.get("/me")
    async def me(token: str = Depends(oauth2)) -> dict:
        return {}

    r = await TestClient(app).get("/me")
    assert r.status == 401


# ---- APIKeyHeader -----------------------------------------------------------

async def test_api_key_header_extracts_key():
    key_scheme = APIKeyHeader(name="X-API-Key")
    app = Velox()

    @app.get("/data")
    async def ep(key: str = Depends(key_scheme)) -> dict:
        return {"key": key}

    r = await TestClient(app).get("/data", headers={"x-api-key": "secret"})
    assert r.status == 200
    assert r.json == {"key": "secret"}


async def test_api_key_header_missing_returns_403():
    key_scheme = APIKeyHeader(name="X-API-Key")
    app = Velox()

    @app.get("/data")
    async def ep(key: str = Depends(key_scheme)) -> dict:
        return {}

    r = await TestClient(app).get("/data")
    assert r.status == 403


# ---- APIKeyQuery ------------------------------------------------------------

async def test_api_key_query_extracts_key():
    key_scheme = APIKeyQuery(name="api_key")
    app = Velox()

    @app.get("/data")
    async def ep(key: str = Depends(key_scheme)) -> dict:
        return {"key": key}

    r = await TestClient(app).get("/data", query="api_key=qkey")
    assert r.status == 200
    assert r.json == {"key": "qkey"}


# ---- HTTPBearer -------------------------------------------------------------

async def test_http_bearer_extracts_token():
    bearer = HTTPBearer()
    app = Velox()

    @app.get("/protected")
    async def ep(token: str = Depends(bearer)) -> dict:
        return {"token": token}

    r = await TestClient(app).get("/protected", headers={"authorization": "Bearer tok"})
    assert r.status == 200
    assert r.json == {"token": "tok"}


# ---- HTTPBasic --------------------------------------------------------------

async def test_http_basic_extracts_credentials():
    basic = HTTPBasic()
    app = Velox()

    @app.get("/admin")
    async def ep(creds: HTTPBasicCredentials = Depends(basic)) -> dict:
        return {"user": creds.username, "pass": creds.password}

    cred = base64.b64encode(b"alice:secret").decode()
    r = await TestClient(app).get("/admin", headers={"authorization": f"Basic {cred}"})
    assert r.status == 200
    assert r.json == {"user": "alice", "pass": "secret"}


async def test_http_basic_missing_returns_401():
    basic = HTTPBasic()
    app = Velox()

    @app.get("/admin")
    async def ep(creds: HTTPBasicCredentials = Depends(basic)) -> dict:
        return {}

    r = await TestClient(app).get("/admin")
    assert r.status == 401


# ---- Auto-registration in OpenAPI ------------------------------------------

async def test_oauth2_scheme_auto_registered_in_openapi():
    oauth2 = OAuth2PasswordBearer(tokenUrl="/token")
    app = Velox()

    @app.get("/me")
    async def me(token: str = Depends(oauth2)) -> dict:
        return {}

    doc = app.openapi()
    assert "OAuth2PasswordBearer" in doc["components"]["securitySchemes"]


async def test_api_key_header_scheme_auto_registered():
    key_scheme = APIKeyHeader(name="X-API-Key", scheme_name="MyAPIKey")
    app = Velox()

    @app.get("/data")
    async def ep(key: str = Depends(key_scheme)) -> dict:
        return {}

    doc = app.openapi()
    assert "MyAPIKey" in doc["components"]["securitySchemes"]
    assert doc["components"]["securitySchemes"]["MyAPIKey"]["in"] == "header"


async def test_bearer_scheme_openapi_definition():
    bearer = HTTPBearer(scheme_name="BearerAuth")
    app = Velox()

    @app.get("/p")
    async def ep(t: str = Depends(bearer)) -> dict:
        return {}

    doc = app.openapi()
    scheme = doc["components"]["securitySchemes"]["BearerAuth"]
    assert scheme["type"] == "http"
    assert scheme["scheme"] == "bearer"
