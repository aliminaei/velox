"""Security scheme extractors for use with Depends().

Each class is a callable that extracts credentials from a Request and raises
HTTPException if the credential is missing/invalid.  They also carry
``scheme_name`` and ``openapi_scheme`` attributes used for automatic OpenAPI
security-scheme registration.

Usage::

    oauth2 = OAuth2PasswordBearer(tokenUrl="/token")

    @app.get("/me")
    async def me(token: str = Depends(oauth2)) -> dict:
        ...
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

from .exceptions import HTTPException
from .requests import Request


class SecurityScheme:
    """Base class; subclasses must set ``scheme_name`` and ``openapi_scheme``."""

    scheme_name: str

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# OAuth2
# ---------------------------------------------------------------------------

class OAuth2PasswordBearer(SecurityScheme):
    """Extract a Bearer token; documents an OAuth2 password flow in OpenAPI."""

    def __init__(self, tokenUrl: str, scheme_name: str = "OAuth2PasswordBearer") -> None:
        self.tokenUrl = tokenUrl
        self.scheme_name = scheme_name

    async def __call__(self, request: Request) -> str:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise HTTPException(
                401, "Not authenticated",
                headers={"www-authenticate": "Bearer"},
            )
        return auth[7:]

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        return {
            "type": "oauth2",
            "flows": {"password": {"tokenUrl": self.tokenUrl, "scopes": {}}},
        }


# ---------------------------------------------------------------------------
# API Key schemes
# ---------------------------------------------------------------------------

class APIKeyHeader(SecurityScheme):
    """Extract an API key from a named request header."""

    def __init__(self, name: str, scheme_name: str | None = None) -> None:
        self.name = name
        self.scheme_name = scheme_name or f"APIKey_{name}"

    async def __call__(self, request: Request) -> str:
        val = request.headers.get(self.name.lower())
        if not val:
            raise HTTPException(403, "Missing API key")
        return val

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        return {"type": "apiKey", "in": "header", "name": self.name}


class APIKeyQuery(SecurityScheme):
    """Extract an API key from a named query parameter."""

    def __init__(self, name: str, scheme_name: str | None = None) -> None:
        self.name = name
        self.scheme_name = scheme_name or f"APIKey_{name}"

    async def __call__(self, request: Request) -> str:
        val = request.query_params.get(self.name)
        if not val:
            raise HTTPException(403, "Missing API key")
        return val

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        return {"type": "apiKey", "in": "query", "name": self.name}


# ---------------------------------------------------------------------------
# HTTP schemes
# ---------------------------------------------------------------------------

class HTTPBearer(SecurityScheme):
    """Extract a Bearer token from the Authorization header."""

    def __init__(self, scheme_name: str = "BearerAuth") -> None:
        self.scheme_name = scheme_name

    async def __call__(self, request: Request) -> str:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise HTTPException(
                401, "Not authenticated",
                headers={"www-authenticate": "Bearer"},
            )
        return auth[7:]

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        return {"type": "http", "scheme": "bearer"}


@dataclass
class HTTPBasicCredentials:
    username: str
    password: str


class HTTPBasic(SecurityScheme):
    """Extract and decode HTTP Basic auth credentials."""

    def __init__(self, scheme_name: str = "BasicAuth") -> None:
        self.scheme_name = scheme_name

    async def __call__(self, request: Request) -> HTTPBasicCredentials:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("basic "):
            raise HTTPException(
                401, "Not authenticated",
                headers={"www-authenticate": "Basic"},
            )
        try:
            decoded = base64.b64decode(auth[6:]).decode("utf-8")
            username, _, password = decoded.partition(":")
        except Exception:
            raise HTTPException(400, "Invalid Basic auth encoding")
        return HTTPBasicCredentials(username=username, password=password)

    @property
    def openapi_scheme(self) -> dict[str, Any]:
        return {"type": "http", "scheme": "basic"}
