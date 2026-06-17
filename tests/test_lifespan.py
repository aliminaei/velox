"""Lifespan protocol: startup/shutdown hooks, including failure."""
import pytest

from velox import Velox


async def _drive_lifespan(app, fail_startup=False):
    """Feed startup then shutdown through the ASGI lifespan channel."""
    inbox = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
    outbox = []

    async def receive():
        return inbox.pop(0)

    async def send(m):
        outbox.append(m)

    await app({"type": "lifespan"}, receive, send)
    return outbox


async def test_startup_and_shutdown_hooks_run():
    app = Velox()
    events = []

    @app.on_startup
    def s():
        events.append("startup")

    @app.on_shutdown
    def d():
        events.append("shutdown")

    out = await _drive_lifespan(app)
    assert events == ["startup", "shutdown"]
    assert out[0]["type"] == "lifespan.startup.complete"
    assert out[1]["type"] == "lifespan.shutdown.complete"


async def test_async_lifespan_hooks():
    app = Velox()
    events = []

    @app.on_startup
    async def s():
        events.append("astart")

    @app.on_shutdown
    async def d():
        events.append("ashut")

    await _drive_lifespan(app)
    assert events == ["astart", "ashut"]


async def test_startup_failure_reported():
    app = Velox()

    @app.on_startup
    def boom():
        raise RuntimeError("cannot start")

    inbox = [{"type": "lifespan.startup"}]
    outbox = []

    async def receive():
        return inbox.pop(0) if inbox else {"type": "lifespan.shutdown"}

    async def send(m):
        outbox.append(m)
        if m["type"] == "lifespan.startup.failed":
            inbox.append({"type": "lifespan.shutdown"})

    await app({"type": "lifespan"}, receive, send)
    assert outbox[0]["type"] == "lifespan.startup.failed"
    assert "cannot start" in outbox[0]["message"]


async def test_unsupported_scope_type_raises():
    app = Velox()

    async def receive():
        return {}

    async def send(m):
        pass

    with pytest.raises(RuntimeError, match="Unsupported scope"):
        await app({"type": "websocket"}, receive, send)
