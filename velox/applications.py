"""Velox: a lightweight, fast-startup ASGI framework with Pydantic + OpenAPI + DI."""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from .dependencies import Depends, SolvedDependencies
from .exceptions import HTTPException
from .openapi import build_openapi
from .params import (
    EndpointPlan,
    RequestValidationError,
    build_plan,
    resolve_args,
)
from .requests import (
    HTMLResponse,
    JSONResponse,
    PayloadTooLarge,
    Request,
    Response,
    StreamingResponse,
)
from .routing import Router, _PARAM_RE

logger = logging.getLogger("velox")
_access_logger = logging.getLogger("velox.access")

Middleware = Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]

_SWAGGER_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css">
</head><body><div id="swagger-ui"></div>
<script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
<script>window.onload=()=>{{SwaggerUIBundle({{url:'{openapi_url}',dom_id:'#swagger-ui'}});}}</script>
</body></html>"""

_REDOC_HTML = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
</head><body><redoc spec-url="{openapi_url}"></redoc>
<script src="https://cdn.jsdelivr.net/npm/redoc@next/bundles/redoc.standalone.js"></script>
</body></html>"""


class Velox:
    def __init__(
        self,
        title: str = "Velox",
        version: str = "0.1.0",
        description: str = "",
        docs_url: str | None = "/docs",
        redoc_url: str | None = "/redoc",
        openapi_url: str | None = "/openapi.json",
        dependencies: list[Depends] | None = None,
        # Body limits
        max_body_size: int | None = 2_000_000,
        body_receive_timeout: float | None = 30.0,
        max_json_depth: int | None = 20,
        # Request limits (enforced before routing)
        max_header_count: int | None = 100,
        max_query_string_length: int | None = 8_192,
        # Debug mode: re-raise unhandled exceptions instead of returning 500
        debug: bool = False,
        # CORS — set allow_origins to enable
        allow_origins: list[str] | None = None,
        allow_methods: list[str] | None = None,
        allow_headers: list[str] | None = None,
        allow_credentials: bool = False,
        cors_max_age: int = 600,
        # Request ID — set header name to enable; None to disable
        request_id_header: str | None = "x-request-id",
        # Access log — emit one log line per request via velox.access logger
        access_log: bool = False,
        # OpenAPI security schemes (added to components.securitySchemes)
        security_schemes: dict[str, Any] | None = None,
    ) -> None:
        self.title = title
        self.version = version
        self.description = description
        self.docs_url = docs_url
        self.redoc_url = redoc_url
        self.openapi_url = openapi_url
        self.max_body_size = max_body_size
        self.body_receive_timeout = body_receive_timeout
        self.max_json_depth = max_json_depth
        self.max_header_count = max_header_count
        self.max_query_string_length = max_query_string_length
        self.debug = debug
        self.request_id_header = request_id_header.lower() if request_id_header else None
        self.access_log = access_log
        self.security_schemes = security_schemes
        self.router = Router()
        self._plans: dict[int, EndpointPlan] = {}
        self._openapi_cache: dict[str, Any] | None = None
        self._startup: list[Callable[[], Any]] = []
        self._shutdown: list[Callable[[], Any]] = []
        self._middleware: list[Middleware] = []
        self._exc_handlers: dict[type, Callable[[Request, Exception], Any]] = {}
        self.dependencies = dependencies or []
        # dep overrides: original callable -> replacement callable (for testing)
        self.dependency_overrides: dict[Callable[..., Any], Callable[..., Any]] = {}
        # CORS config
        self.allow_origins = allow_origins
        self.allow_credentials = allow_credentials
        self.cors_max_age = cors_max_age
        self._cors_allow_methods = allow_methods or [
            "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT"
        ]
        self._cors_allow_headers = allow_headers or ["*"]

    # ---- registration ---------------------------------------------------
    def route(
        self, path: str, methods: list[str],
        dependencies: list[Depends] | None = None, **meta: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            route = self.router.add(path, fn, methods, meta)
            param_names = {m.group(1) for m in _PARAM_RE.finditer(path)}
            plan = build_plan(fn, param_names)
            extra = [*self.dependencies, *(dependencies or [])]
            if extra:
                from .params import FieldPlan, ParamSource
                from .dependencies import analyze_dependency
                for i, dep in enumerate(extra):
                    node = analyze_dependency(dep, build_plan)
                    plan.fields.append(
                        FieldPlan(f"__dep{i}", ParamSource.DEPENDS, True,
                                  None, None, False, dep=node, inject=False)
                    )
            self._plans[id(route)] = plan
            self._openapi_cache = None
            return fn
        return decorator

    def get(self, path: str, **kw: Any): return self.route(path, ["GET"], **kw)
    def post(self, path: str, **kw: Any): return self.route(path, ["POST"], **kw)
    def put(self, path: str, **kw: Any): return self.route(path, ["PUT"], **kw)
    def patch(self, path: str, **kw: Any): return self.route(path, ["PATCH"], **kw)
    def delete(self, path: str, **kw: Any): return self.route(path, ["DELETE"], **kw)

    def on_startup(self, fn): self._startup.append(fn); return fn
    def on_shutdown(self, fn): self._shutdown.append(fn); return fn

    def middleware(self, fn: Middleware) -> Middleware:
        """Register an async middleware: ``async def m(request, call_next)``."""
        self._middleware.append(fn)
        return fn

    def exception_handler(self, exc_type: type):
        def deco(fn): self._exc_handlers[exc_type] = fn; return fn
        return deco

    # ---- openapi --------------------------------------------------------
    def openapi(self) -> dict[str, Any]:
        if self._openapi_cache is None:
            pairs = [(r, self._plans[id(r)]) for r in self.router.routes]
            self._openapi_cache = build_openapi(
                pairs, self.title, self.version, self.description,
                security_schemes=self.security_schemes,
            )
        return self._openapi_cache

    # ---- ASGI -----------------------------------------------------------
    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        typ = scope["type"]
        if typ == "lifespan":
            await self._lifespan(receive, send); return
        if typ != "http":
            raise RuntimeError(f"Unsupported scope type {typ!r}")

        request = Request(
            scope, receive,
            max_body_size=self.max_body_size,
            max_json_depth=self.max_json_depth,
            body_receive_timeout=self.body_receive_timeout,
        )

        # Assign/generate request ID before dispatching so handlers can access it.
        if self.request_id_header:
            incoming = request.headers.get(self.request_id_header)
            request.request_id = incoming or uuid.uuid4().hex

        response = await self._dispatch(request)
        await response(send)

    async def _dispatch(self, request: Request) -> Response:
        _start = time.perf_counter() if self.access_log else 0.0

        async def endpoint_handler(req: Request) -> Response:
            return await self._handle(req)

        handler = endpoint_handler
        for mw in reversed(self._middleware):
            handler = self._wrap(mw, handler)
        try:
            response = await handler(request)
        except Exception as exc:  # noqa: BLE001
            response = await self._handle_exception(request, exc)

        # Attach request ID to response so clients can correlate.
        if self.request_id_header and request.request_id:
            response.raw_headers[self.request_id_header] = request.request_id

        if self.allow_origins is not None:
            self._apply_cors(request, response)

        if self.access_log:
            ms = (time.perf_counter() - _start) * 1000
            rid = f"[{request.request_id}] " if request.request_id else ""
            _access_logger.info(
                "%s%s %s %d %.1fms", rid, request.method, request.path,
                response.status_code, ms,
            )

        return response

    @staticmethod
    def _wrap(mw: Middleware, nxt):
        async def wrapped(req: Request) -> Response:
            return await mw(req, nxt)
        return wrapped

    def _check_request_limits(self, request: Request) -> None:
        """Enforce header count and query-string size limits early."""
        if self.max_header_count is not None:
            if len(request.scope.get("headers", [])) > self.max_header_count:
                raise HTTPException(431, "Too many headers")
        if self.max_query_string_length is not None:
            qs = request.scope.get("query_string", b"")
            if len(qs) > self.max_query_string_length:
                raise HTTPException(400, "Query string too large")

    def _handle_options(self, path: str) -> Response:
        """Return 200 with Allow header listing methods registered for path."""
        allowed: set[str] = set()
        for route in self.router.routes:
            if route.match(path) is not None:
                allowed |= route.methods
        if not allowed:
            raise HTTPException(404)
        if "GET" in allowed:
            allowed.add("HEAD")
        allowed.add("OPTIONS")
        return Response(status_code=200, headers={"allow": ", ".join(sorted(allowed))})

    def _get_allowed_origin(self, origin: str) -> str | None:
        """Return the origin to echo, '*', or None if the request origin is not allowed."""
        if "*" in self.allow_origins:
            return origin if self.allow_credentials else "*"
        if origin in self.allow_origins:
            return origin
        return None

    def _apply_cors(self, request: Request, response: Response) -> None:
        """Attach CORS response headers based on the configured policy."""
        origin = request.headers.get("origin")
        if not origin:
            return
        allowed_origin = self._get_allowed_origin(origin)
        if not allowed_origin:
            return
        response.raw_headers["access-control-allow-origin"] = allowed_origin
        if self.allow_credentials:
            response.raw_headers["access-control-allow-credentials"] = "true"
        if allowed_origin != "*":
            response.raw_headers.setdefault("vary", "Origin")
        if request.method == "OPTIONS":
            response.raw_headers["access-control-allow-methods"] = ", ".join(
                self._cors_allow_methods
            )
            response.raw_headers["access-control-allow-headers"] = ", ".join(
                self._cors_allow_headers
            )
            response.raw_headers["access-control-max-age"] = str(self.cors_max_age)

    async def _handle(self, request: Request) -> Response:
        method = request.method
        path = request.path
        is_head = method == "HEAD"

        self._check_request_limits(request)

        # Built-in routes: serve to both GET and HEAD.
        if method in ("GET", "HEAD") and path == self.openapi_url:
            r = JSONResponse(self.openapi())
            if is_head: r.body = b""
            return r
        if self.docs_url and method in ("GET", "HEAD") and path == self.docs_url:
            r = HTMLResponse(_SWAGGER_HTML.format(title=self.title, openapi_url=self.openapi_url))
            if is_head: r.body = b""
            return r
        if self.redoc_url and method in ("GET", "HEAD") and path == self.redoc_url:
            r = HTMLResponse(_REDOC_HTML.format(title=self.title, openapi_url=self.openapi_url))
            if is_head: r.body = b""
            return r

        # OPTIONS: respond with the set of methods allowed for this path.
        if method == "OPTIONS":
            return self._handle_options(path)

        # HEAD falls back to GET for route matching.
        effective_method = "GET" if is_head else method
        route, params_or_code = self.router.resolve(effective_method, path)
        if route is None:
            raise HTTPException(params_or_code)

        request.path_params = params_or_code
        plan = self._plans[id(route)]
        solved = SolvedDependencies(overrides=self.dependency_overrides)
        try:
            kwargs = await resolve_args(plan, request, solved)
            result = route.endpoint(**kwargs)
            if plan.is_async:
                result = await result
            response = self._coerce(result, plan)
        finally:
            await solved.close()

        # Strip body for HEAD — StreamingResponse needs special handling since
        # it doesn't buffer: return an empty regular response with same metadata.
        if is_head:
            if isinstance(response, StreamingResponse):
                response = Response(
                    status_code=response.status_code,
                    headers=dict(response.raw_headers),
                    media_type=response.media_type,
                )
            else:
                response.body = b""
        return response

    def _coerce(self, result: Any, plan: EndpointPlan) -> Response:
        if isinstance(result, (Response, StreamingResponse)):
            return result
        if isinstance(result, BaseModel):
            return JSONResponse(result.model_dump(mode="json"))
        if plan.return_model is not None and isinstance(result, dict):
            return JSONResponse(plan.return_model.model_validate(result).model_dump(mode="json"))
        return JSONResponse(result)

    async def _handle_exception(self, request: Request, exc: Exception) -> Response:
        # User-registered handlers take priority (exact type, then MRO).
        for et in type(exc).__mro__:
            if et in self._exc_handlers:
                res = self._exc_handlers[et](request, exc)
                if hasattr(res, "__await__"):
                    res = await res
                return res
        if isinstance(exc, RequestValidationError):
            return JSONResponse({"detail": exc.errors}, status_code=422)
        if isinstance(exc, PayloadTooLarge):
            return JSONResponse({"detail": "Request body too large"}, status_code=413)
        if isinstance(exc, HTTPException):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code,
                                headers=exc.headers)
        if self.debug:
            raise exc
        logger.exception(
            "Unhandled exception during %s %s", request.method, request.path, exc_info=exc
        )
        return JSONResponse({"detail": "Internal Server Error"}, status_code=500)

    async def _lifespan(self, receive: Any, send: Any) -> None:
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                try:
                    for fn in self._startup:
                        r = fn()
                        if hasattr(r, "__await__"): await r
                    await send({"type": "lifespan.startup.complete"})
                except Exception as e:  # noqa: BLE001
                    await send({"type": "lifespan.startup.failed", "message": str(e)})
            elif msg["type"] == "lifespan.shutdown":
                for fn in self._shutdown:
                    r = fn()
                    if hasattr(r, "__await__"): await r
                await send({"type": "lifespan.shutdown.complete"})
                return
