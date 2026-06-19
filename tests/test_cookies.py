"""Cookie parameter source and set_cookie / delete_cookie on Response."""
import pytest

from velox import Velox, Cookie, Request
from velox.requests import Response, JSONResponse
from tests.client import TestClient


async def test_cookie_param_extracted():
    app = Velox()

    @app.get("/me")
    async def ep(session: str = Cookie()) -> dict:
        return {"session": session}

    r = await TestClient(app).get("/me", headers={"cookie": "session=abc123"})
    assert r.status == 200
    assert r.json == {"session": "abc123"}


async def test_cookie_param_alias():
    app = Velox()

    @app.get("/me")
    async def ep(tok: str = Cookie(alias="auth-token")) -> dict:
        return {"tok": tok}

    r = await TestClient(app).get("/me", headers={"cookie": "auth-token=xyz"})
    assert r.status == 200
    assert r.json == {"tok": "xyz"}


async def test_cookie_param_missing_required_returns_422():
    app = Velox()

    @app.get("/me")
    async def ep(session: str = Cookie()) -> dict:
        return {"session": session}

    r = await TestClient(app).get("/me")
    assert r.status == 422


async def test_cookie_param_optional_with_default():
    app = Velox()

    @app.get("/me")
    async def ep(theme: str = Cookie(default="light")) -> dict:
        return {"theme": theme}

    r = await TestClient(app).get("/me")
    assert r.status == 200
    assert r.json == {"theme": "light"}


async def test_request_cookies_property():
    app = Velox()

    @app.get("/")
    async def ep(req: Request) -> dict:
        return dict(req.cookies)

    r = await TestClient(app).get("/", headers={"cookie": "a=1; b=2"})
    assert r.json == {"a": "1", "b": "2"}


async def test_set_cookie_header_on_response():
    app = Velox()

    @app.get("/login")
    async def ep() -> dict:
        resp = JSONResponse({"ok": True})
        resp.set_cookie("session", "tok123", httponly=True, max_age=3600)
        return resp

    r = await TestClient(app).get("/login")
    assert r.status == 200
    # Collect all Set-Cookie headers (TestClient merges headers; look for any containing session)
    cookie_header = r.headers.get("set-cookie", "")
    assert "session=tok123" in cookie_header
    assert "HttpOnly" in cookie_header
    assert "Max-Age=3600" in cookie_header


async def test_delete_cookie_sets_max_age_zero():
    app = Velox()

    @app.get("/logout")
    async def ep() -> dict:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie("session")
        return resp

    r = await TestClient(app).get("/logout")
    assert "Max-Age=0" in r.headers.get("set-cookie", "")


async def test_multiple_set_cookie_headers():
    app = Velox()

    @app.get("/")
    async def ep() -> dict:
        resp = JSONResponse({})
        resp.set_cookie("a", "1")
        resp.set_cookie("b", "2")
        return resp

    r = await TestClient(app).get("/")
    # The raw header list should contain two set-cookie tuples.
    # Our TestClient merges headers by key — to verify both exist we call the app directly.
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    import json
    scope = {"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": []}
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    cookie_headers = [
        v.decode("latin-1")
        for k, v in start["headers"]
        if k == b"set-cookie"
    ]
    assert len(cookie_headers) == 2
    names = {h.split("=")[0] for h in cookie_headers}
    assert names == {"a", "b"}
