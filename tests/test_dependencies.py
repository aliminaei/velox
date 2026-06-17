"""Dependency injection: sub-deps, caching, yield teardown (incl. error path)."""
import pytest

from velox import Velox, Depends, HTTPException, Header
from tests.client import TestClient


async def test_simple_dependency():
    app = Velox()

    def dep() -> int:
        return 7

    @app.get("/x")
    async def x(v: int = Depends(dep)) -> dict:
        return {"v": v}

    r = await TestClient(app).get("/x")
    assert r.json == {"v": 7}


async def test_async_dependency():
    app = Velox()

    async def dep() -> str:
        return "async"

    @app.get("/x")
    async def x(v: str = Depends(dep)) -> dict:
        return {"v": v}

    r = await TestClient(app).get("/x")
    assert r.json == {"v": "async"}


async def test_dependency_can_read_request_params():
    app = Velox()

    def auth(token: str = Header(alias="x-token")) -> dict:
        if token != "secret":
            raise HTTPException(401, "bad token")
        return {"user": "ali"}

    @app.get("/me")
    async def me(user: dict = Depends(auth)) -> dict:
        return user

    c = TestClient(app)
    assert (await c.get("/me", headers={"x-token": "secret"})).json == {"user": "ali"}
    assert (await c.get("/me", headers={"x-token": "no"})).status == 401
    assert (await c.get("/me")).status == 422  # missing header


async def test_subdependency_resolved_once_per_request():
    app = Velox()
    calls = {"n": 0}

    def base() -> int:
        calls["n"] += 1
        return calls["n"]

    def a(v: int = Depends(base)) -> int:
        return v

    def b(v: int = Depends(base)) -> int:
        return v

    @app.get("/diamond")
    async def diamond(x: int = Depends(a), y: int = Depends(b)) -> dict:
        return {"x": x, "y": y, "calls": calls["n"]}

    r = await TestClient(app).get("/diamond")
    # base() must run exactly once even though two deps need it
    assert r.json["calls"] == 1
    assert r.json["x"] == r.json["y"] == 1


async def test_use_cache_false_resolves_each_time():
    app = Velox()
    calls = {"n": 0}

    def base() -> int:
        calls["n"] += 1
        return calls["n"]

    def a(v: int = Depends(base, use_cache=False)) -> int:
        return v

    def b(v: int = Depends(base, use_cache=False)) -> int:
        return v

    @app.get("/x")
    async def x(p: int = Depends(a), q: int = Depends(b)) -> dict:
        return {"calls": calls["n"]}

    r = await TestClient(app).get("/x")
    assert r.json["calls"] == 2


async def test_yield_dependency_teardown_runs():
    app = Velox()
    events = []

    async def db():
        events.append("open")
        yield {"conn": 1}
        events.append("close")

    @app.get("/x")
    async def x(d: dict = Depends(db)) -> dict:
        events.append("handler")
        return d

    r = await TestClient(app).get("/x")
    assert r.json == {"conn": 1}
    assert events == ["open", "handler", "close"]


async def test_yield_teardown_runs_even_when_handler_raises():
    """The flagged case: teardown MUST run on the error path."""
    app = Velox()
    events = []

    async def db():
        events.append("open")
        try:
            yield {"conn": 1}
        finally:
            events.append("close")

    @app.get("/boom")
    async def boom(d: dict = Depends(db)) -> dict:
        events.append("handler")
        raise HTTPException(500, "kaboom")

    r = await TestClient(app).get("/boom")
    assert r.status == 500
    # critical assertion: 'close' present despite the raise
    assert events == ["open", "handler", "close"]


async def test_sync_yield_dependency_teardown():
    app = Velox()
    events = []

    def res():
        events.append("acquire")
        try:
            yield "R"
        finally:
            events.append("release")

    @app.get("/x")
    async def x(r: str = Depends(res)) -> dict:
        return {"r": r}

    await TestClient(app).get("/x")
    assert events == ["acquire", "release"]


async def test_teardown_lifo_order():
    app = Velox()
    events = []

    def first():
        events.append("first-open")
        yield 1
        events.append("first-close")

    def second():
        events.append("second-open")
        yield 2
        events.append("second-close")

    @app.get("/x")
    async def x(a: int = Depends(first), b: int = Depends(second)) -> dict:
        return {}

    await TestClient(app).get("/x")
    # LIFO: second opened last, closes first
    assert events == ["first-open", "second-open", "second-close", "first-close"]


async def test_circular_dependency_detected_at_registration():
    app = Velox()

    def a(x=None):
        return x

    # Build a real cycle: a depends on b, b depends on a.
    def b(v=Depends(a)):
        return v

    a.__defaults__ = (Depends(b),)

    with pytest.raises(RuntimeError, match="Circular"):
        @app.get("/x")
        async def x(v=Depends(a)) -> dict:
            return {}


async def test_route_level_dependency():
    app = Velox()
    seen = {"checked": False}

    def gate() -> None:
        seen["checked"] = True

    @app.get("/x", dependencies=[Depends(gate)])
    async def x() -> dict:
        return {"ok": True}

    r = await TestClient(app).get("/x")
    assert r.json == {"ok": True} and seen["checked"]


async def test_app_level_dependency_runs_for_all_routes():
    seen = {"n": 0}

    def gate() -> None:
        seen["n"] += 1

    app = Velox(dependencies=[Depends(gate)])

    @app.get("/a")
    async def a() -> dict:
        return {}

    @app.get("/b")
    async def b() -> dict:
        return {}

    c = TestClient(app)
    await c.get("/a")
    await c.get("/b")
    assert seen["n"] == 2
