"""Property-based tests using Hypothesis for routing and parameter binding."""
import pytest
from hypothesis import given, settings, assume
from hypothesis import strategies as st

from velox import Velox, Request
from tests.client import TestClient


# ---------------------------------------------------------------------------
# Routing: registered paths always resolve correctly
# ---------------------------------------------------------------------------

_SAFE_PATH_SEGMENT = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd"), whitelist_characters="-_"),
    min_size=1,
    max_size=20,
)


@given(segment=_SAFE_PATH_SEGMENT)
@settings(max_examples=50)
def test_registered_path_always_resolves(segment):
    """Any safe path segment registered as a route must return 200."""
    import asyncio

    app = Velox()
    path = f"/{segment}"

    @app.get(path)
    async def ep() -> dict:
        return {"ok": True}

    async def run():
        r = await TestClient(app).get(path)
        assert r.status == 200

    asyncio.get_event_loop().run_until_complete(run())


@given(segment=_SAFE_PATH_SEGMENT)
@settings(max_examples=50)
def test_unregistered_path_returns_404(segment):
    """A path that was never registered must return 404."""
    import asyncio

    app = Velox()

    @app.get("/registered")
    async def ep() -> dict:
        return {}

    assume(segment != "registered")

    async def run():
        r = await TestClient(app).get(f"/{segment}")
        assert r.status == 404

    asyncio.get_event_loop().run_until_complete(run())


# ---------------------------------------------------------------------------
# Parameter binding: integers always round-trip
# ---------------------------------------------------------------------------

@given(n=st.integers(min_value=-(2**31), max_value=2**31 - 1))
@settings(max_examples=100)
def test_integer_path_param_round_trips(n):
    """Any 32-bit integer stored in a path param must be returned unchanged."""
    import asyncio

    app = Velox()

    @app.get("/n/{value:int}")
    async def ep(value: int) -> dict:
        return {"v": value}

    async def run():
        r = await TestClient(app).get(f"/n/{n}")
        assert r.status == 200
        assert r.json["v"] == n

    asyncio.get_event_loop().run_until_complete(run())


@given(s=st.text(min_size=0, max_size=200))
@settings(max_examples=50)
def test_missing_required_query_param_always_422(s):
    """Any query string that does NOT include 'n' must produce 422 (required param)."""
    import asyncio

    app = Velox()

    @app.get("/q")
    async def ep(n: int) -> dict:
        return {"n": n}

    assume("n=" not in s)

    async def run():
        r = await TestClient(app).get("/q", query=s)
        assert r.status == 422

    asyncio.get_event_loop().run_until_complete(run())


# ---------------------------------------------------------------------------
# Query param: valid int values always parse; non-int strings always 422
# ---------------------------------------------------------------------------

@given(n=st.integers())
@settings(max_examples=100)
def test_valid_int_query_param_accepted(n):
    """Any integer passed as a query param must parse and round-trip."""
    import asyncio

    app = Velox()

    @app.get("/q")
    async def ep(n: int) -> dict:
        return {"n": n}

    async def run():
        r = await TestClient(app).get("/q", query=f"n={n}")
        assert r.status == 200
        assert r.json["n"] == n

    asyncio.get_event_loop().run_until_complete(run())


@given(s=st.text(alphabet=st.characters(whitelist_categories=("L",)), min_size=1, max_size=20))
@settings(max_examples=50)
def test_non_numeric_int_query_param_always_422(s):
    """Any alphabetic string passed as an int query param must produce 422."""
    import asyncio

    app = Velox()

    @app.get("/q")
    async def ep(n: int) -> dict:
        return {"n": n}

    async def run():
        r = await TestClient(app).get("/q", query=f"n={s}")
        assert r.status == 422

    asyncio.get_event_loop().run_until_complete(run())


# ---------------------------------------------------------------------------
# JSON body: deeply nested dicts always refuse beyond the depth limit
# ---------------------------------------------------------------------------

def _build_nested(depth: int) -> dict:
    obj: dict = {}
    cur = obj
    for _ in range(depth):
        cur["x"] = {}
        cur = cur["x"]
    return obj


@given(depth=st.integers(min_value=22, max_value=50))
@settings(max_examples=20)
def test_deep_json_always_rejected(depth):
    """JSON nested beyond max_json_depth=20 must always return 400."""
    import asyncio, json

    app = Velox(max_json_depth=20)

    @app.post("/body")
    async def ep(req: Request) -> dict:
        await req.json()
        return {}

    async def run():
        body = json.dumps(_build_nested(depth)).encode()
        r = await TestClient(app).post("/body", raw_body=body)
        assert r.status == 400

    asyncio.get_event_loop().run_until_complete(run())


@given(depth=st.integers(min_value=0, max_value=19))
@settings(max_examples=20)
def test_shallow_json_always_accepted(depth):
    """JSON nested within max_json_depth=20 must always be accepted."""
    import asyncio, json

    app = Velox(max_json_depth=20)

    @app.post("/body")
    async def ep(req: Request) -> dict:
        data = await req.json()
        return {"ok": True}

    async def run():
        body = json.dumps(_build_nested(depth)).encode()
        r = await TestClient(app).post("/body", raw_body=body)
        assert r.status == 200

    asyncio.get_event_loop().run_until_complete(run())
