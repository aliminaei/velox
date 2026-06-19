"""BackgroundTasks: tasks run after the response is sent."""
import asyncio

import pytest

from velox import Velox, BackgroundTasks
from tests.client import TestClient


async def test_background_task_runs_after_response():
    app = Velox()
    log = []

    def record(value):
        log.append(value)

    @app.post("/go")
    async def ep(bg: BackgroundTasks) -> dict:
        bg.add_task(record, "done")
        return {"queued": True}

    r = await TestClient(app).post("/go")
    assert r.status == 200
    assert r.json == {"queued": True}
    assert log == ["done"]


async def test_async_background_task():
    app = Velox()
    log = []

    async def async_record(value):
        await asyncio.sleep(0)
        log.append(value)

    @app.post("/go")
    async def ep(bg: BackgroundTasks) -> dict:
        bg.add_task(async_record, "async-done")
        return {}

    await TestClient(app).post("/go")
    assert "async-done" in log


async def test_multiple_background_tasks_run_in_order():
    app = Velox()
    log = []

    @app.post("/go")
    async def ep(bg: BackgroundTasks) -> dict:
        bg.add_task(log.append, 1)
        bg.add_task(log.append, 2)
        bg.add_task(log.append, 3)
        return {}

    await TestClient(app).post("/go")
    assert log == [1, 2, 3]


async def test_background_task_not_used_when_not_declared():
    """Endpoints without BackgroundTasks should work normally."""
    app = Velox()

    @app.get("/plain")
    async def ep() -> dict:
        return {"ok": True}

    r = await TestClient(app).get("/plain")
    assert r.status == 200


async def test_background_task_exception_does_not_affect_response():
    """A failing background task is logged but does not raise to the client."""
    app = Velox()

    def bad_task():
        raise ValueError("kaboom")

    @app.post("/go")
    async def ep(bg: BackgroundTasks) -> dict:
        bg.add_task(bad_task)
        return {"ok": True}

    r = await TestClient(app).post("/go")
    # Response should still be 200; the exception is swallowed + logged.
    assert r.status == 200
    assert r.json == {"ok": True}


async def test_background_task_kwargs():
    app = Velox()
    log = {}

    def record(key, value):
        log[key] = value

    @app.post("/go")
    async def ep(bg: BackgroundTasks) -> dict:
        bg.add_task(record, key="x", value=99)
        return {}

    await TestClient(app).post("/go")
    assert log == {"x": 99}
