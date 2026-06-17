"""Routing: path compilation, converters, matching, method resolution."""
import pytest

from velox import Velox
from velox.routing import compile_path, Router
from tests.client import TestClient


def test_compile_static_path():
    pattern, conv = compile_path("/health")
    assert pattern.match("/health")
    assert not pattern.match("/health/x")
    assert conv == {}


def test_compile_int_converter():
    pattern, conv = compile_path("/items/{id:int}")
    m = pattern.match("/items/42")
    assert m and conv["id"]("42") == 42
    assert pattern.match("/items/abc") is None


def test_compile_float_converter():
    pattern, conv = compile_path("/p/{x:float}")
    assert pattern.match("/p/3.14")
    assert conv["x"]("3.14") == 3.14


def test_compile_path_converter_matches_slashes():
    pattern, conv = compile_path("/files/{rest:path}")
    m = pattern.match("/files/a/b/c.txt")
    assert m and m.group("rest") == "a/b/c.txt"


def test_unknown_converter_raises():
    with pytest.raises(ValueError):
        compile_path("/x/{y:uuid}")


def test_router_405_vs_404():
    r = Router()
    r.add("/items/{id:int}", lambda: None, ["GET"])
    route, code = r.resolve("GET", "/items/1")
    assert route is not None
    route, code = r.resolve("POST", "/items/1")  # path matches, method no
    assert route is None and code == 405
    route, code = r.resolve("GET", "/nope")  # no path match
    assert route is None and code == 404


async def test_trailing_segments_not_greedy():
    app = Velox()

    @app.get("/items/{id:int}")
    async def h(id: int) -> dict:
        return {"id": id}

    c = TestClient(app)
    r = await c.get("/items/5/extra")
    assert r.status == 404
