"""Signed cookie session middleware."""
import pytest

from velox import Velox, Request
from velox.sessions import SessionMiddleware
from tests.client import TestClient


def _client_with_session(secret: str = "test-secret") -> tuple:
    app = Velox()
    app.middleware(SessionMiddleware(secret_key=secret))
    return app, TestClient(app)


async def test_session_set_and_read():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="s3cr3t"))

    @app.post("/set")
    async def set_ep(req: Request) -> dict:
        req.session["user"] = "alice"
        return {"ok": True}

    @app.get("/get")
    async def get_ep(req: Request) -> dict:
        return {"user": req.session.get("user")}

    client = TestClient(app)

    # First request: set the session.
    r1 = await client.post("/set")
    assert r1.status == 200
    cookie = r1.headers.get("set-cookie", "")
    assert "session=" in cookie

    # Extract cookie value to send on next request.
    session_val = next(
        part.split("=", 1)[1].split(";")[0]
        for part in cookie.split(",")
        if "session=" in part
    )

    # Second request: read the session.
    r2 = await client.get("/get", headers={"cookie": f"session={session_val}"})
    assert r2.status == 200
    assert r2.json == {"user": "alice"}


async def test_session_starts_empty():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="s3cr3t"))

    @app.get("/")
    async def ep(req: Request) -> dict:
        return {"keys": list(req.session.keys())}

    r = await TestClient(app).get("/")
    assert r.json == {"keys": []}


async def test_tampered_session_cookie_resets():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="s3cr3t"))

    @app.get("/")
    async def ep(req: Request) -> dict:
        return {"user": req.session.get("user", "nobody")}

    # Send a cookie with an invalid signature.
    r = await TestClient(app).get(
        "/", headers={"cookie": "session=fakepayload.invalidsig"}
    )
    assert r.status == 200
    assert r.json == {"user": "nobody"}


async def test_session_cookie_httponly():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="s3cr3t"))

    @app.get("/")
    async def ep(req: Request) -> dict:
        req.session["x"] = 1
        return {}

    r = await TestClient(app).get("/")
    assert "HttpOnly" in r.headers.get("set-cookie", "")


async def test_https_only_sets_secure_flag():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="s3cr3t", https_only=True))

    @app.get("/")
    async def ep(req: Request) -> dict:
        return {}

    r = await TestClient(app).get("/")
    assert "Secure" in r.headers.get("set-cookie", "")


async def test_request_session_property():
    app = Velox()
    app.middleware(SessionMiddleware(secret_key="key"))

    @app.get("/")
    async def ep(req: Request) -> dict:
        return {"type": type(req.session).__name__}

    r = await TestClient(app).get("/")
    assert r.json == {"type": "dict"}
