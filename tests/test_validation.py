"""Parameter binding + Pydantic validation across sources."""
import pytest
from pydantic import BaseModel, Field

from velox import Velox, Query, Header, Request
from tests.client import TestClient


class Item(BaseModel):
    name: str
    price: float = Field(gt=0)
    tags: list[str] = []


def make_app() -> Velox:
    app = Velox()

    @app.get("/items/{item_id:int}")
    async def get_item(item_id: int) -> dict:
        return {"id": item_id, "type": str(type(item_id).__name__)}

    @app.post("/items")
    async def create(item: Item) -> dict:
        return item.model_dump()

    @app.get("/search")
    def search(q: str, limit: int = 10) -> dict:
        return {"q": q, "limit": limit}

    @app.get("/opt")
    def opt(flag: bool = Query(False)) -> dict:
        return {"flag": flag}

    @app.get("/head")
    def head(token: str = Header(alias="x-token")) -> dict:
        return {"token": token}

    @app.get("/raw")
    async def raw(request: Request) -> dict:
        return {"path": request.path, "method": request.method}

    return app


async def test_path_coercion():
    c = TestClient(make_app())
    r = await c.get("/items/42")
    assert r.status == 200 and r.json == {"id": 42, "type": "int"}


async def test_path_type_mismatch_is_404():
    c = TestClient(make_app())
    r = await c.get("/items/notanint")
    assert r.status == 404


async def test_body_validation_ok():
    c = TestClient(make_app())
    r = await c.post("/items", json_body={"name": "W", "price": 9.5})
    assert r.status == 200 and r.json["price"] == 9.5


async def test_body_validation_error_422():
    c = TestClient(make_app())
    r = await c.post("/items", json_body={"name": "W", "price": -1})
    assert r.status == 422
    err = r.json["detail"][0]
    assert err["loc"] == ["body", "item", "price"]
    assert err["type"] == "greater_than"


async def test_missing_required_query_422():
    c = TestClient(make_app())
    r = await c.get("/search")  # q missing
    assert r.status == 422
    assert r.json["detail"][0]["loc"] == ["query", "q"]


async def test_query_default_applied():
    c = TestClient(make_app())
    r = await c.get("/search", query="q=hi")
    assert r.json == {"q": "hi", "limit": 10}


async def test_query_coercion_int():
    c = TestClient(make_app())
    r = await c.get("/search", query="q=hi&limit=3")
    assert r.json["limit"] == 3 and isinstance(r.json["limit"], int)


async def test_bool_query_coercion():
    c = TestClient(make_app())
    r = await c.get("/opt", query="flag=true")
    assert r.json == {"flag": True}


async def test_header_param_with_alias():
    c = TestClient(make_app())
    r = await c.get("/head", headers={"x-token": "abc"})
    assert r.json == {"token": "abc"}


async def test_missing_header_422():
    c = TestClient(make_app())
    r = await c.get("/head")
    assert r.status == 422
    assert r.json["detail"][0]["loc"] == ["header", "token"]


async def test_request_injection():
    c = TestClient(make_app())
    r = await c.get("/raw")
    assert r.json == {"path": "/raw", "method": "GET"}


async def test_chunked_body_assembly():
    c = TestClient(make_app())
    r = await c.post(
        "/items", json_body={"name": "chunked", "price": 1.0}, chunked=True
    )
    assert r.status == 200 and r.json["name"] == "chunked"


async def test_malformed_json_body_422():
    c = TestClient(make_app())
    r = await c.post("/items", raw_body=b"{not json")
    assert r.status == 422
