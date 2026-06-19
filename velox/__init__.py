"""Velox - a lightweight, fast-startup ASGI web framework.

FastAPI-like ergonomics (type-hint driven validation, DI, auto OpenAPI docs)
with a single runtime dependency (Pydantic) and a minimal ASGI core.
"""
from .applications import Velox
from .background import BackgroundTasks
from .dependencies import Depends
from .exceptions import HTTPException
from .params import Body, Cookie, Header, Path, Query
from .requests import (
    EventSourceResponse,
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PayloadTooLarge,
    PlainTextResponse,
    RedirectResponse,
    Request,
    Response,
    ServerSentEvent,
    StreamingResponse,
)
from .security import (
    APIKeyHeader,
    APIKeyQuery,
    HTTPBasic,
    HTTPBasicCredentials,
    HTTPBearer,
    OAuth2PasswordBearer,
)
from .testing import AsyncTestClient, TestClient as SyncTestClient
from .websocket import WebSocket, WebSocketDisconnect, WebSocketState

__version__ = "0.3.0"
__all__ = [
    # App
    "Velox",
    # DI
    "Depends",
    "BackgroundTasks",
    # Exceptions
    "HTTPException",
    "PayloadTooLarge",
    # Request / Response
    "Request",
    "Response",
    "JSONResponse",
    "HTMLResponse",
    "PlainTextResponse",
    "StreamingResponse",
    "RedirectResponse",
    "FileResponse",
    "EventSourceResponse",
    "ServerSentEvent",
    # Parameter markers
    "Query",
    "Path",
    "Body",
    "Header",
    "Cookie",
    # Security
    "OAuth2PasswordBearer",
    "APIKeyHeader",
    "APIKeyQuery",
    "HTTPBearer",
    "HTTPBasic",
    "HTTPBasicCredentials",
    # WebSocket
    "WebSocket",
    "WebSocketDisconnect",
    "WebSocketState",
    # Testing
    "AsyncTestClient",
    "SyncTestClient",
]
