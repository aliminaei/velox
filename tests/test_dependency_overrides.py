"""dependency_overrides: substitute deps at test time without modifying source."""
import pytest

from velox import Velox, Depends, HTTPException
from tests.client import TestClient


# ---- basic override ----------------------------------------------------

async def test_override_replaces_dependency_value():
    app = Velox()

    def get_user() -> str:
        return "real-user"

    @app.get("/me")
    async def me(user: str = Depends(get_user)) -> dict:
        return {"user": user}

    app.dependency_overrides[get_user] = lambda: "test-user"
    r = await TestClient(app).get("/me")
    assert r.json == {"user": "test-user"}


async def test_removing_override_restores_original():
    app = Velox()

    def get_val() -> int:
        return 1

    @app.get("/v")
    async def v(n: int = Depends(get_val)) -> dict:
        return {"n": n}

    app.dependency_overrides[get_val] = lambda: 99
    assert (await TestClient(app).get("/v")).json == {"n": 99}

    del app.dependency_overrides[get_val]
    assert (await TestClient(app).get("/v")).json == {"n": 1}


# ---- async override ----------------------------------------------------

async def test_async_override():
    app = Velox()

    async def get_db():
        return "real-db"

    @app.get("/db")
    async def ep(db: str = Depends(get_db)) -> dict:
        return {"db": db}

    async def fake_db():
        return "fake-db"

    app.dependency_overrides[get_db] = fake_db
    r = await TestClient(app).get("/db")
    assert r.json == {"db": "fake-db"}


# ---- generator override ------------------------------------------------

async def test_generator_override():
    app = Velox()
    teardowns = []

    def real_conn():
        yield "real"
        teardowns.append("real-teardown")

    @app.get("/conn")
    async def ep(conn: str = Depends(real_conn)) -> dict:
        return {"conn": conn}

    def fake_conn():
        yield "fake"
        teardowns.append("fake-teardown")

    app.dependency_overrides[real_conn] = fake_conn
    r = await TestClient(app).get("/conn")
    assert r.json == {"conn": "fake"}
    assert "fake-teardown" in teardowns
    assert "real-teardown" not in teardowns


# ---- override with sub-dependency -------------------------------------

async def test_override_can_itself_have_dependencies():
    app = Velox()

    def get_role() -> str:
        return "user"

    def get_user(role: str = Depends(get_role)) -> dict:
        return {"name": "real", "role": role}

    @app.get("/me")
    async def me(u: dict = Depends(get_user)) -> dict:
        return u

    def mock_role() -> str:
        return "admin"

    def mock_user(role: str = Depends(mock_role)) -> dict:
        return {"name": "mock", "role": role}

    app.dependency_overrides[get_user] = mock_user
    r = await TestClient(app).get("/me")
    assert r.json == {"name": "mock", "role": "admin"}


# ---- caching behaviour with overrides ---------------------------------

async def test_override_cached_per_request():
    app = Velox()
    call_count = {"n": 0}

    def original() -> int:
        return 0

    @app.get("/x")
    async def ep(a: int = Depends(original), b: int = Depends(original)) -> dict:
        return {"a": a, "b": b}

    def mock() -> int:
        call_count["n"] += 1
        return 42

    app.dependency_overrides[original] = mock
    r = await TestClient(app).get("/x")
    assert r.json == {"a": 42, "b": 42}
    # Default use_cache=True means the mock is called once, not twice.
    assert call_count["n"] == 1


# ---- empty overrides dict has no effect --------------------------------

async def test_empty_overrides_uses_original():
    app = Velox()

    def get_v() -> str:
        return "original"

    @app.get("/v")
    async def ep(v: str = Depends(get_v)) -> dict:
        return {"v": v}

    assert app.dependency_overrides == {}
    r = await TestClient(app).get("/v")
    assert r.json == {"v": "original"}
