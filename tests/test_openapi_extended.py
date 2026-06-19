"""OpenAPI quality improvements: HEADER/COOKIE params, HTTPValidationError,
multi-status responses, operationId format, humanized summary, servers/contact/license."""
import pytest

from velox import Velox, Header, Cookie, Query
from tests.client import TestClient


# ---- HEADER params in schema ------------------------------------------------

async def test_header_param_documented_in_openapi():
    app = Velox()

    @app.get("/h")
    async def ep(x_auth: str = Header(alias="x-auth")) -> dict:
        return {}

    doc = app.openapi()
    params = doc["paths"]["/h"]["get"]["parameters"]
    header_param = next((p for p in params if p["in"] == "header"), None)
    assert header_param is not None
    assert header_param["name"] == "x-auth"


# ---- COOKIE params in schema ------------------------------------------------

async def test_cookie_param_documented_in_openapi():
    app = Velox()

    @app.get("/c")
    async def ep(session: str = Cookie()) -> dict:
        return {}

    doc = app.openapi()
    params = doc["paths"]["/c"]["get"]["parameters"]
    cookie_param = next((p for p in params if p["in"] == "cookie"), None)
    assert cookie_param is not None
    assert cookie_param["name"] == "session"


# ---- HTTPValidationError schema always present ------------------------------

async def test_http_validation_error_schema_in_components():
    app = Velox()

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert "HTTPValidationError" in doc["components"]["schemas"]
    schema = doc["components"]["schemas"]["HTTPValidationError"]
    assert schema["type"] == "object"
    assert "detail" in schema["properties"]


async def test_422_response_references_http_validation_error():
    app = Velox()

    @app.get("/required")
    async def ep(n: int = Query()) -> dict:
        return {}

    doc = app.openapi()
    responses = doc["paths"]["/required"]["get"]["responses"]
    assert "422" in responses
    assert "$ref" in str(responses["422"])


# ---- Multi-status responses -------------------------------------------------

async def test_extra_responses_merged_in_openapi():
    app = Velox()

    @app.get("/items", responses={404: {"description": "Not found"}, 500: {"description": "Error"}})
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    responses = doc["paths"]["/items"]["get"]["responses"]
    assert "404" in responses
    assert responses["404"]["description"] == "Not found"
    assert "500" in responses


async def test_extra_responses_with_model():
    from pydantic import BaseModel
    app = Velox()

    class ErrorModel(BaseModel):
        detail: str

    @app.get("/items", responses={404: {"description": "Not found", "model": ErrorModel}})
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    responses = doc["paths"]["/items"]["get"]["responses"]
    assert "404" in responses
    assert "content" in responses["404"]


# ---- Humanized summary ------------------------------------------------------

async def test_humanized_summary_from_function_name():
    app = Velox()

    @app.get("/x")
    async def get_user_profile() -> dict:
        return {}

    doc = app.openapi()
    op = doc["paths"]["/x"]["get"]
    assert op["summary"] == "Get User Profile"


async def test_explicit_summary_takes_priority():
    app = Velox()

    @app.get("/x", summary="My Custom Summary")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert doc["paths"]["/x"]["get"]["summary"] == "My Custom Summary"


# ---- Unique operationId format ----------------------------------------------

async def test_operation_id_format():
    app = Velox()

    @app.get("/items/{id:int}")
    async def get_item(id: int) -> dict:
        return {}

    doc = app.openapi()
    op_id = doc["paths"]["/items/{id}"]["get"]["operationId"]
    # Format: {method}_{path_slug}_{fn_name}
    assert op_id.startswith("get_")
    assert "get_item" in op_id


# ---- Servers / contact / license --------------------------------------------

async def test_servers_in_openapi():
    app = Velox(servers=[{"url": "https://api.example.com", "description": "Production"}])

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert "servers" in doc
    assert doc["servers"][0]["url"] == "https://api.example.com"


async def test_contact_in_openapi_info():
    app = Velox(contact={"name": "Support", "email": "support@example.com"})

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert doc["info"]["contact"]["email"] == "support@example.com"


async def test_license_in_openapi_info():
    app = Velox(license_info={"name": "MIT", "url": "https://opensource.org/licenses/MIT"})

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert doc["info"]["license"]["name"] == "MIT"


async def test_tags_metadata_in_openapi():
    app = Velox(tags_metadata=[{"name": "items", "description": "Item endpoints"}])

    @app.get("/x")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert "tags" in doc
    assert doc["tags"][0]["name"] == "items"


# ---- response_description ---------------------------------------------------

async def test_response_description_meta():
    app = Velox()

    @app.get("/x", response_description="Returns the item")
    async def ep() -> dict:
        return {}

    doc = app.openapi()
    assert doc["paths"]["/x"]["get"]["responses"]["200"]["description"] == "Returns the item"
