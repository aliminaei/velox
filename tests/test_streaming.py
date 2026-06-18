"""StreamingResponse: async generator body, HEAD compatibility, coercion."""
import pytest

from velox import Velox, StreamingResponse
from tests.client import TestClient


async def test_streaming_response_sends_all_chunks():
    app = Velox()

    async def gen():
        yield b"hello"
        yield b" "
        yield b"world"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/plain")

    r = await TestClient(app).get("/s")
    assert r.status == 200
    assert r.body_bytes == b"hello world"


async def test_streaming_response_status_code():
    app = Velox()

    async def gen():
        yield b"partial"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), status_code=206, media_type="text/plain")

    r = await TestClient(app).get("/s")
    assert r.status == 206


async def test_streaming_response_content_type():
    app = Velox()

    async def gen():
        yield b"data"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/event-stream")

    r = await TestClient(app).get("/s")
    assert "text/event-stream" in r.content_type


async def test_streaming_response_string_chunks_encoded_as_utf8():
    app = Velox()

    async def gen():
        yield "héllo"
        yield " wörld"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/plain")

    r = await TestClient(app).get("/s")
    assert r.body_bytes == "héllo wörld".encode("utf-8")


async def test_streaming_response_custom_headers():
    app = Velox()

    async def gen():
        yield b"x"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), headers={"x-custom": "yes"})

    r = await TestClient(app).get("/s")
    assert r.headers.get("x-custom") == "yes"


async def test_head_on_streaming_endpoint_returns_empty_body():
    app = Velox()

    async def gen():
        yield b"lots of data"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/plain")

    r = await TestClient(app).head("/s")
    assert r.status == 200
    assert r.body_bytes == b""
    assert "text/plain" in r.content_type


async def test_streaming_response_no_content_length_header():
    app = Velox()

    async def gen():
        yield b"data"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen())

    r = await TestClient(app).get("/s")
    # Streaming responses use chunked encoding — no content-length.
    assert "content-length" not in r.headers


async def test_streaming_response_with_cors():
    app = Velox(allow_origins=["*"])

    async def gen():
        yield b"stream"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/plain")

    r = await TestClient(app).get("/s", headers={"origin": "https://example.com"})
    assert r.headers.get("access-control-allow-origin") == "*"
    assert r.body_bytes == b"stream"


async def test_streaming_response_with_request_id():
    app = Velox(request_id_header="x-request-id")

    async def gen():
        yield b"hi"

    @app.get("/s")
    async def ep():
        return StreamingResponse(gen(), media_type="text/plain")

    r = await TestClient(app).get("/s")
    assert "x-request-id" in r.headers
    assert len(r.headers["x-request-id"]) == 32  # uuid4 hex
