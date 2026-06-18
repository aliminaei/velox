"""Application behaviour: responses, errors, middleware, lifespan, OpenAPI."""
import pytest
from pydantic import BaseModel

from velox import (
    Velox,
    HTTPException,
    JSONResponse,
    PlainTextResponse,
    Request,
)
from tests.client import TestClient


async def test_dict_response_serialized_json():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {"a": 1}

    r = await TestClient(app).get("/x")
    assert r.content_type == "application/json" and r.json == {"a": 1}


async def test_model_return_serialized():
    app = Velox()

    class Out(BaseModel):
        id: int
        name: str

    @app.get("/x")
    async def x() -> Out:
        return Out(id=1, name="z")

    r = await TestClient(app).get("/x")
    assert r.json == {"id": 1, "name": "z"}


async def test_dict_coerced_to_return_model():
    app = Velox()

    class Out(BaseModel):
        id: int

    @app.get("/x")
    async def x() -> Out:
        return {"id": "5"}  # str coerced to int by model

    r = await TestClient(app).get("/x")
    assert r.json == {"id": 5}


async def test_explicit_response_passthrough():
    app = Velox()

    @app.get("/x")
    async def x():
        return PlainTextResponse("hello", status_code=201)

    r = await TestClient(app).get("/x")
    assert r.status == 201 and r.text == "hello"
    assert r.content_type == "text/plain"


async def test_http_exception():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        raise HTTPException(403, "nope")

    r = await TestClient(app).get("/x")
    assert r.status == 403 and r.json == {"detail": "nope"}


async def test_http_exception_default_detail():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        raise HTTPException(404)

    r = await TestClient(app).get("/x")
    assert r.json == {"detail": "Not Found"}


async def test_http_exception_custom_headers():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        raise HTTPException(401, "auth", headers={"www-authenticate": "Bearer"})

    r = await TestClient(app).get("/x")
    assert r.headers.get("www-authenticate") == "Bearer"


async def test_custom_exception_handler():
    app = Velox()

    class MyError(Exception):
        pass

    @app.exception_handler(MyError)
    def handle(request: Request, exc: MyError):
        return JSONResponse({"custom": str(exc)}, status_code=400)

    @app.get("/x")
    async def x() -> dict:
        raise MyError("boom")

    r = await TestClient(app).get("/x")
    assert r.status == 400 and r.json == {"custom": "boom"}


async def test_unhandled_exception_returns_500():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        raise ValueError("unexpected")

    # No handler registered, debug=False (default) -> safe 500, no traceback leaked.
    r = await TestClient(app).get("/x")
    assert r.status == 500
    assert r.json == {"detail": "Internal Server Error"}
    assert "unexpected" not in r.text
    assert "Traceback" not in r.text


async def test_unhandled_exception_reraises_in_debug_mode():
    app = Velox(debug=True)

    @app.get("/x")
    async def x() -> dict:
        raise ValueError("unexpected")

    # debug=True -> framework re-raises for server logs.
    with pytest.raises(ValueError, match="unexpected"):
        await TestClient(app).get("/x")


async def test_middleware_can_modify_response():
    app = Velox()

    @app.middleware
    async def add(request, call_next):
        resp = await call_next(request)
        resp.raw_headers["x-mw"] = "1"
        return resp

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).get("/x")
    assert r.headers.get("x-mw") == "1"


async def test_middleware_order():
    app = Velox()
    order = []

    @app.middleware
    async def outer(request, call_next):
        order.append("outer-in")
        resp = await call_next(request)
        order.append("outer-out")
        return resp

    @app.middleware
    async def inner(request, call_next):
        order.append("inner-in")
        resp = await call_next(request)
        order.append("inner-out")
        return resp

    @app.get("/x")
    async def x() -> dict:
        order.append("handler")
        return {}

    await TestClient(app).get("/x")
    assert order == ["outer-in", "inner-in", "handler", "inner-out", "outer-out"]


async def test_method_not_allowed():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {}

    r = await TestClient(app).delete("/x")
    assert r.status == 405


async def test_not_found():
    app = Velox()
    r = await TestClient(app).get("/nope")
    assert r.status == 404


async def test_openapi_structure():
    app = Velox(title="T", version="9.9")

    class In(BaseModel):
        x: int

    class Out(BaseModel):
        y: int

    @app.post("/things/{tid:int}", tags=["things"], summary="Make a thing")
    async def make(tid: int, body: In) -> Out:
        """Creates a thing."""
        return Out(y=tid)

    doc = app.openapi()
    assert doc["openapi"] == "3.1.0"
    assert doc["info"] == {"title": "T", "version": "9.9"}
    op = doc["paths"]["/things/{tid}"]["post"]
    assert op["summary"] == "Make a thing"
    assert op["tags"] == ["things"]
    assert op["description"] == "Creates a thing."
    # path param documented
    params = {p["name"]: p for p in op["parameters"]}
    assert params["tid"]["in"] == "path" and params["tid"]["required"]
    # request body schema ref + component present
    ref = op["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert ref == "#/components/schemas/In"
    assert "In" in doc["components"]["schemas"]
    assert "Out" in doc["components"]["schemas"]


async def test_openapi_served_and_cached():
    app = Velox()

    @app.get("/x")
    async def x() -> dict:
        return {}

    c = TestClient(app)
    r = await c.get("/openapi.json")
    assert r.status == 200 and r.json["openapi"] == "3.1.0"
    # cache identity holds until a route is added
    assert app.openapi() is app.openapi()


async def test_docs_endpoints_served():
    app = Velox()
    c = TestClient(app)
    assert (await c.get("/docs")).status == 200
    assert "swagger" in (await c.get("/docs")).text.lower()
    assert (await c.get("/redoc")).status == 200
    assert "redoc" in (await c.get("/redoc")).text.lower()


async def test_adding_route_invalidates_openapi_cache():
    app = Velox()

    @app.get("/a")
    async def a() -> dict:
        return {}

    doc1 = app.openapi()

    @app.get("/b")
    async def b() -> dict:
        return {}

    doc2 = app.openapi()
    assert "/b" not in doc1["paths"]
    assert "/b" in doc2["paths"]
