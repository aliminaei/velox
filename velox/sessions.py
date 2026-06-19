"""Signed-cookie session middleware for Velox.

Uses HMAC-SHA256 with no additional runtime dependencies (pure stdlib).

Cookie format::

    base64url(json(session_dict)).hmac_sha256_hex

Usage::

    from velox.sessions import SessionMiddleware

    app.middleware(SessionMiddleware(secret_key="change-me"))

    @app.get("/")
    async def home(request: Request) -> dict:
        count = request.session.get("visits", 0) + 1
        request.session["visits"] = count
        return {"visits": count}
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
from typing import Any

from .requests import Request, Response

logger = logging.getLogger("velox.sessions")


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(s: str) -> bytes:
    padding = 4 - len(s) % 4
    if padding != 4:
        s += "=" * padding
    return base64.urlsafe_b64decode(s)


def _sign(secret: str, payload: str) -> str:
    return hmac.new(
        secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()


class SessionMiddleware:
    """Velox middleware that maintains a signed, cookie-backed session dict.

    Args:
        secret_key: HMAC signing secret — keep this private.
        session_cookie: Name of the session cookie (default ``"session"``).
        max_age: Cookie Max-Age in seconds (default 14 days).
        https_only: Set the Secure flag on the cookie.
        same_site: SameSite attribute (``"lax"``, ``"strict"``, or ``"none"``).
    """

    def __init__(
        self,
        secret_key: str,
        session_cookie: str = "session",
        max_age: int = 14 * 24 * 3600,
        https_only: bool = False,
        same_site: str = "lax",
    ) -> None:
        self.secret_key = secret_key
        self.session_cookie = session_cookie
        self.max_age = max_age
        self.https_only = https_only
        self.same_site = same_site

    async def __call__(self, request: Request, call_next: Any) -> Response:
        # ---- Decode session from incoming cookie ----
        raw = request.cookies.get(self.session_cookie, "")
        session: dict[str, Any] = {}
        if raw:
            try:
                if "." in raw:
                    payload_b64, sig = raw.rsplit(".", 1)
                    expected = _sign(self.secret_key, payload_b64)
                    if hmac.compare_digest(expected, sig):
                        session = json.loads(_b64url_decode(payload_b64))
            except Exception:
                logger.debug("Session decode failed; starting fresh", exc_info=True)
                session = {}
        request.scope["session"] = session

        # ---- Call the rest of the middleware / endpoint ----
        response = await call_next(request)

        # ---- Serialize and sign session back to cookie ----
        current = request.scope.get("session", {})
        payload_b64 = _b64url_encode(
            json.dumps(current, separators=(",", ":")).encode("utf-8")
        )
        sig = _sign(self.secret_key, payload_b64)
        cookie_value = f"{payload_b64}.{sig}"
        response.set_cookie(
            self.session_cookie,
            cookie_value,
            max_age=self.max_age,
            httponly=True,
            samesite=self.same_site,
            secure=self.https_only,
        )
        return response
