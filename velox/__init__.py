"""Velox - a lightweight, fast-startup ASGI web framework.

FastAPI-like ergonomics (type-hint driven validation, DI, auto OpenAPI docs)
with a single runtime dependency (Pydantic) and a minimal ASGI core.
"""
from .applications import Velox
from .dependencies import Depends
from .exceptions import HTTPException
from .params import Body, Header, Path, Query
from .requests import (
    HTMLResponse,
    JSONResponse,
    PayloadTooLarge,
    PlainTextResponse,
    Request,
    Response,
    StreamingResponse,
)

__version__ = "0.2.0"
__all__ = [
    "Velox",
    "Depends",
    "HTTPException",
    "PayloadTooLarge",
    "Request",
    "Response",
    "JSONResponse",
    "HTMLResponse",
    "PlainTextResponse",
    "StreamingResponse",
    "Query",
    "Path",
    "Body",
    "Header",
]
