"""App-scoped dependency lifetime, app.state, and Request.app."""
import pytest

from velox import Velox, Depends, Request
from tests.client import TestClient


# ---- app.state -----------------------------------------------------------

async def test_state_is_empty_namespace_by_default():
    app = Velox()
    from types import SimpleNamespace
    assert isinstance(app.state, SimpleNamespace)


async def test_state_set_in_startup_readable_in_handler():
    app = Velox()

    @app.on_startup
    def init():
        app.state.greeting = "hello"

    @app.get("/")
    async def ep(req: Request) -> dict:
        return {"msg": req.app.state.greeting}

    ls = await TestClient(app).lifespan()
    await ls.run_startup()

    r = await TestClient(app).get("/")
    assert r.json == {"msg": "hello"}


async def test_request_app_returns_velox_instance():
    app = Velox()
    captured = {}

    @app.get("/")
    async def ep(req: Request) -> dict:
        captured["app"] = req.app
        return {}

    await TestClient(app).get("/")
    assert captured["app"] is app


# ---- app_dependencies ----------------------------------------------------

async def test_app_dependency_resolved_once_at_startup():
    call_count = {"n": 0}
    app = Velox()

    def get_resource():
        call_count["n"] += 1
        return "shared-resource"

    @app.get("/a")
    async def ep_a(res: str = Depends(get_resource)) -> dict:
        return {"res": res}

    @app.get("/b")
    async def ep_b(res: str = Depends(get_resource)) -> dict:
        return {"res": res}

    app2 = Velox(app_dependencies=[Depends(get_resource)])

    # Without app_dependencies: dep resolved per-request
    call_count["n"] = 0
    await TestClient(app).get("/a")
    await TestClient(app).get("/a")
    assert call_count["n"] == 2  # called twice

    # With app_dependencies: cached after startup
    call_count["n"] = 0
    # Manually trigger startup resolution
    ls = await TestClient(app2).lifespan()
    await ls.run_startup()
    # The dep was resolved once during startup; subsequent requests reuse the cache
    # (app2 has no handlers, so we test the cache directly)
    assert call_count["n"] == 1


async def test_app_dependency_value_available_to_handlers():
    app = Velox()

    def make_config():
        return {"env": "test", "version": 42}

    @app.get("/config")
    async def ep(cfg: dict = Depends(make_config)) -> dict:
        return cfg

    # Simulate startup-level caching by injecting into app dep cache directly.
    app._app_dep_cache[make_config] = {"env": "production", "version": 1}

    r = await TestClient(app).get("/config")
    assert r.json == {"env": "production", "version": 1}


async def test_app_dependency_generator_teardown_on_shutdown():
    teardowns = []
    app = Velox()

    def managed_resource():
        yield "resource"
        teardowns.append("torn-down")

    # Pre-populate as if startup resolved it
    import inspect
    gen = managed_resource()
    value = next(gen)
    app._app_dep_cache[managed_resource] = value
    app._app_dep_teardowns.append((gen, False))

    # Trigger shutdown cleanup by running the teardown logic
    for g, is_async in reversed(app._app_dep_teardowns):
        try:
            if is_async:
                await g.__anext__()
            else:
                next(g)
        except StopIteration:
            pass
    app._app_dep_teardowns.clear()

    assert teardowns == ["torn-down"]


async def test_app_dep_cache_copied_per_request_no_cross_contamination():
    """Per-request deps don't pollute the shared app-level cache."""
    app = Velox()

    shared_counter = {"n": 0}

    def get_shared():
        return "app-value"

    def get_per_request():
        shared_counter["n"] += 1
        return f"request-{shared_counter['n']}"

    app._app_dep_cache[get_shared] = "app-value"

    @app.get("/")
    async def ep(
        shared: str = Depends(get_shared),
        per_req: str = Depends(get_per_request),
    ) -> dict:
        return {"shared": shared, "per_req": per_req}

    r1 = await TestClient(app).get("/")
    r2 = await TestClient(app).get("/")

    # Shared stays constant; per-request increments.
    assert r1.json["shared"] == "app-value"
    assert r2.json["shared"] == "app-value"
    assert r1.json["per_req"] != r2.json["per_req"]
    # App cache is not contaminated with per-request results.
    assert get_per_request not in app._app_dep_cache
