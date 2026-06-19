"""StaticFiles ASGI app and app.mount()."""
import os
import tempfile
from pathlib import Path

import pytest

from velox import Velox
from velox.staticfiles import StaticFiles
from tests.client import TestClient


def _make_dir_with_files(files: dict[str, bytes]) -> str:
    tmpdir = tempfile.mkdtemp()
    for name, content in files.items():
        fpath = Path(tmpdir) / name
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_bytes(content)
    return tmpdir


async def test_static_file_served():
    tmpdir = _make_dir_with_files({"style.css": b"body{}"})
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).get("/static/style.css")
        assert r.status == 200
        assert r.body_bytes == b"body{}"
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_content_type_detection():
    tmpdir = _make_dir_with_files({"app.js": b"console.log(1)"})
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).get("/static/app.js")
        assert r.status == 200
        assert "javascript" in r.content_type
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_file_not_found_returns_404():
    tmpdir = tempfile.mkdtemp()
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).get("/static/missing.txt")
        assert r.status == 404
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_path_traversal_rejected():
    tmpdir = _make_dir_with_files({"file.txt": b"secret"})
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).get("/static/../etc/passwd")
        # Should be 404 (traversal rejected) not 200
        assert r.status == 404
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_head_request():
    tmpdir = _make_dir_with_files({"f.txt": b"hello"})
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).head("/static/f.txt")
        assert r.status == 200
        assert r.body_bytes == b""
        assert "content-length" in r.headers
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_html_serves_index():
    tmpdir = _make_dir_with_files({"index.html": b"<h1>home</h1>"})
    try:
        app = Velox()
        app.mount("/", StaticFiles(directory=tmpdir, html=True))

        r = await TestClient(app).get("/")
        assert r.status == 200
        assert b"home" in r.body_bytes
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_mount_does_not_intercept_unmatched_paths():
    tmpdir = tempfile.mkdtemp()
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        @app.get("/api/v1")
        async def ep() -> dict:
            return {"ok": True}

        r = await TestClient(app).get("/api/v1")
        assert r.status == 200
        assert r.json == {"ok": True}
    finally:
        import shutil; shutil.rmtree(tmpdir)


async def test_static_etag_present():
    tmpdir = _make_dir_with_files({"f.txt": b"data"})
    try:
        app = Velox()
        app.mount("/static", StaticFiles(directory=tmpdir))

        r = await TestClient(app).get("/static/f.txt")
        assert "etag" in r.headers
    finally:
        import shutil; shutil.rmtree(tmpdir)
