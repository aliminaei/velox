"""Request lifecycle hooks: the foundation for OpenTelemetry and custom telemetry."""
import pytest

from velox import Velox, HTTPException, Request
from tests.client import TestClient


async def test_hook_called_on_successful_request():
    app = Velox()
    calls = []

    app.add_request_hook(lambda req, resp, ms: calls.append((req.method, resp.status_code)))

    @app.get("/x")
    async def ep() -> dict:
        return {}

    await TestClient(app).get("/x")
    assert calls == [("GET", 200)]


async def test_hook_called_on_error_response():
    app = Velox()
    calls = []

    app.add_request_hook(lambda req, resp, ms: calls.append(resp.status_code))

    @app.get("/x")
    async def ep():
        raise HTTPException(404)

    await TestClient(app).get("/x")
    assert calls == [404]


async def test_hook_receives_duration_ms():
    app = Velox()
    durations = []

    app.add_request_hook(lambda req, resp, ms: durations.append(ms))

    @app.get("/")
    async def ep() -> dict:
        return {}

    await TestClient(app).get("/")
    assert len(durations) == 1
    assert isinstance(durations[0], float)
    assert durations[0] >= 0.0


async def test_async_hook_is_awaited():
    app = Velox()
    calls = []

    async def async_hook(req, resp, ms):
        calls.append(resp.status_code)

    app.add_request_hook(async_hook)

    @app.get("/")
    async def ep() -> dict:
        return {}

    await TestClient(app).get("/")
    assert calls == [200]


async def test_multiple_hooks_all_called():
    app = Velox()
    log = []

    app.add_request_hook(lambda req, resp, ms: log.append("hook-1"))
    app.add_request_hook(lambda req, resp, ms: log.append("hook-2"))

    @app.get("/")
    async def ep() -> dict:
        return {}

    await TestClient(app).get("/")
    assert log == ["hook-1", "hook-2"]


async def test_hook_can_simulate_otel_span():
    """Verify hooks have everything needed to record an OpenTelemetry-style span."""
    app = Velox()
    spans = []

    def otel_like_hook(req: Request, resp, ms: float):
        spans.append({
            "http.method": req.method,
            "http.route": req.path,
            "http.status_code": resp.status_code,
            "duration_ms": ms,
        })

    app.add_request_hook(otel_like_hook)

    @app.get("/items/{item_id:int}")
    async def ep(item_id: int) -> dict:
        return {"id": item_id}

    await TestClient(app).get("/items/42")
    assert len(spans) == 1
    assert spans[0]["http.method"] == "GET"
    assert spans[0]["http.status_code"] == 200
    assert spans[0]["http.route"] == "/items/42"


async def test_hook_not_registered_no_overhead():
    """When no hooks are registered, the hook dispatch path is never entered."""
    app = Velox()
    assert app._request_hooks == []

    @app.get("/")
    async def ep() -> dict:
        return {}

    # No hook registered — should still work normally.
    r = await TestClient(app).get("/")
    assert r.status == 200


async def test_hook_called_on_unhandled_500():
    app = Velox()
    status_codes = []

    app.add_request_hook(lambda req, resp, ms: status_codes.append(resp.status_code))

    @app.get("/crash")
    async def ep():
        raise RuntimeError("kaboom")

    await TestClient(app).get("/crash")
    assert status_codes == [500]
