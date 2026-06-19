"""FileResponse and RedirectResponse."""
import os
import tempfile

import pytest

from velox import Velox
from velox.requests import FileResponse, RedirectResponse
from tests.client import TestClient


async def test_redirect_response_307():
    app = Velox()

    @app.get("/old")
    async def ep():
        return RedirectResponse("/new")

    r = await TestClient(app).get("/old")
    assert r.status == 307
    assert r.headers.get("location") == "/new"


async def test_redirect_response_301():
    app = Velox()

    @app.get("/moved")
    async def ep():
        return RedirectResponse("/here", status_code=301)

    r = await TestClient(app).get("/moved")
    assert r.status == 301
    assert r.headers.get("location") == "/here"


async def test_redirect_response_empty_body():
    app = Velox()

    @app.get("/go")
    async def ep():
        return RedirectResponse("/dest")

    r = await TestClient(app).get("/go")
    assert r.body_bytes == b""


async def test_file_response_serves_content():
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        f.write(b"hello from file")
        path = f.name

    try:
        app = Velox()

        @app.get("/file")
        async def ep():
            return FileResponse(path)

        r = await TestClient(app).get("/file")
        assert r.status == 200
        assert r.body_bytes == b"hello from file"
    finally:
        os.unlink(path)


async def test_file_response_content_type_detection():
    with tempfile.NamedTemporaryFile(suffix=".html", delete=False) as f:
        f.write(b"<h1>hi</h1>")
        path = f.name

    try:
        app = Velox()

        @app.get("/page")
        async def ep():
            return FileResponse(path)

        r = await TestClient(app).get("/page")
        assert "text/html" in r.content_type
    finally:
        os.unlink(path)


async def test_file_response_content_disposition_with_filename():
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(b"%PDF-1.4")
        path = f.name

    try:
        app = Velox()

        @app.get("/dl")
        async def ep():
            return FileResponse(path, filename="report.pdf")

        r = await TestClient(app).get("/dl")
        cd = r.headers.get("content-disposition", "")
        assert "attachment" in cd
        assert "report.pdf" in cd
    finally:
        os.unlink(path)


async def test_file_response_404_for_missing_file():
    app = Velox()

    @app.get("/missing")
    async def ep():
        return FileResponse("/tmp/no_such_file_velox_test.bin")

    r = await TestClient(app).get("/missing")
    assert r.status == 404


async def test_file_response_etag_set():
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
        f.write(b"etag test")
        path = f.name

    try:
        app = Velox()

        @app.get("/f")
        async def ep():
            return FileResponse(path)

        r = await TestClient(app).get("/f")
        assert "etag" in r.headers
    finally:
        os.unlink(path)
