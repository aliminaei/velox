"""Server-Sent Events (EventSourceResponse + ServerSentEvent)."""
import pytest

from velox import Velox
from velox.requests import EventSourceResponse, ServerSentEvent
from tests.client import TestClient


async def test_sse_basic_text():
    app = Velox()

    async def gen():
        yield ServerSentEvent("hello")
        yield ServerSentEvent("world")

    @app.get("/events")
    async def ep():
        return EventSourceResponse(gen())

    r = await TestClient(app).get("/events")
    assert r.status == 200
    assert "text/event-stream" in r.content_type
    text = r.body_bytes.decode()
    assert "data: hello" in text
    assert "data: world" in text


async def test_sse_dict_data_json_encoded():
    app = Velox()

    async def gen():
        yield ServerSentEvent({"key": "value"})

    @app.get("/events")
    async def ep():
        return EventSourceResponse(gen())

    r = await TestClient(app).get("/events")
    assert '"key":"value"' in r.body_bytes.decode()


async def test_sse_event_field():
    async def gen():
        yield ServerSentEvent("msg", event="update")

    sse = ServerSentEvent("msg", event="update")
    encoded = sse.encode().decode()
    assert "event: update" in encoded
    assert "data: msg" in encoded


async def test_sse_id_and_retry():
    sse = ServerSentEvent("x", id="42", retry=3000)
    encoded = sse.encode().decode()
    assert "id: 42" in encoded
    assert "retry: 3000" in encoded


async def test_sse_cache_control_header():
    app = Velox()

    async def gen():
        yield ServerSentEvent("hi")

    @app.get("/events")
    async def ep():
        return EventSourceResponse(gen())

    r = await TestClient(app).get("/events")
    assert r.headers.get("cache-control") == "no-cache"


async def test_sse_multiline_data():
    sse = ServerSentEvent("line1\nline2")
    encoded = sse.encode().decode()
    assert "data: line1" in encoded
    assert "data: line2" in encoded


async def test_sse_string_passthrough():
    """Raw string items are passed through as bytes (not wrapped in ServerSentEvent)."""
    app = Velox()

    async def gen():
        yield "data: raw\n\n"

    @app.get("/events")
    async def ep():
        return EventSourceResponse(gen())

    r = await TestClient(app).get("/events")
    assert b"data: raw" in r.body_bytes
