"""Velox: a lightweight, fast-startup ASGI framework with Pydantic + OpenAPI + DI."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from http import HTTPStatus
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from .dependencies import Depends, SolvedDependencies
from .exceptions import HTTPException
from .openapi import build_openapi
from .params import (
    EndpointPlan,
    ParamSource,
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
        # RFC 7807 Problem Details (application/problem+json) for error responses
        problem_details: bool = False,
        # App-scoped dependencies resolved once at startup, reused across requests
        app_dependencies: list[Depends] | None = None,
        # Root path prefix for docs URLs (also read from ASGI scope["root_path"])
        root_path: str = "",
        # OpenAPI info extensions
        servers: list[dict[str, Any]] | None = None,
        contact: dict[str, Any] | None = None,
        license_info: dict[str, Any] | None = None,
        tags_metadata: list[dict[str, Any]] | None = None,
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
        self.security_schemes: dict[str, Any] = security_schemes or {}
        self.problem_details = problem_details
        self.root_path = root_path
        self.servers = servers
        self.contact = contact
        self.license_info = license_info
        self.tags_metadata = tags_metadata
        # App-level state bag (set values in on_startup, read via request.app.state)
        self.state = SimpleNamespace()
        # App-scoped dependency resolution
        self._app_deps: list[Depends] = app_dependencies or []
        self._app_dep_cache: dict[Callable[..., Any], Any] = {}
        self._app_dep_teardowns: list[tuple[Any, bool]] = []
        # Request lifecycle hooks: fn(request, response, duration_ms) -> None | Awaitable
        self._request_hooks: list[Callable[..., Any]] = []
        self.router = Router()
        self._plans: dict[int, EndpointPlan] = {}
        self._ws_plans: dict[int, EndpointPlan] = {}
        self._mounts: list[tuple[str, Any]] = []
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
                from .params import FieldPlan
                from .dependencies import analyze_dependency
                for i, dep in enumerate(extra):
                    node = analyze_dependency(dep, build_plan)
                    plan.fields.append(
                        FieldPlan(f"__dep{i}", ParamSource.DEPENDS, True,
                                  None, None, False, dep=node, inject=False)
                    )
            # Extract multi-status responses from meta.
            if "responses" in meta:
                plan.extra_responses = meta.pop("responses")
            # Auto-register any security scheme callables found in dependencies.
            self._collect_security_schemes(plan)
            self._plans[id(route)] = plan
            self._openapi_cache = None
            return fn
        return decorator

    def websocket(self, path: str, **meta: Any) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register a WebSocket endpoint."""
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            route = self.router.add(path, fn, [], {**meta, "ws": True})
            param_names = {m.group(1) for m in _PARAM_RE.finditer(path)}
            plan = build_plan(fn, param_names)
            self._ws_plans[id(route)] = plan
            self._openapi_cache = None
            return fn
        return decorator

    def mount(self, prefix: str, asgi_app: Any) -> None:
        """Mount an ASGI sub-application under a URL prefix."""
        self._mounts.append((prefix.rstrip("/"), asgi_app))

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

    def add_request_hook(self, fn: Callable[..., Any]) -> None:
        """Register a hook called after each request.

        Signature: ``hook(request, response, duration_ms)`` — sync or async.
        Hooks are invoked after exception handling and middleware, so they always
        receive the final status code (useful for OpenTelemetry span recording).
        """
        self._request_hooks.append(fn)

    def _collect_security_schemes(self, plan: EndpointPlan) -> None:
        """Walk the plan's dependency tree and auto-register security scheme callables."""
        for f in plan.fields:
            if f.source is ParamSource.DEPENDS and f.dep is not None:
                call = f.dep.call
                if hasattr(call, "openapi_scheme") and hasattr(call, "scheme_name"):
                    self.security_schemes.setdefault(call.scheme_name, call.openapi_scheme)
                # Recurse into sub-dependencies.
                self._collect_security_schemes(f.dep.plan)

    # ---- openapi --------------------------------------------------------
    def openapi(self) -> dict[str, Any]:
        if self._openapi_cache is None:
            pairs = [(r, self._plans[id(r)]) for r in self.router.routes if id(r) in self._plans]
            self._openapi_cache = build_openapi(
                pairs,
                self.title,
                self.version,
                self.description,
                security_schemes=self.security_schemes or None,
                servers=self.servers,
                contact=self.contact,
                license_info=self.license_info,
                tags_metadata=self.tags_metadata,
            )
        return self._openapi_cache

    # ---- ASGI -----------------------------------------------------------
    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        typ = scope["type"]
        if typ == "lifespan":
            await self._lifespan(receive, send)
            return
        if typ == "websocket":
            await self._ws_dispatch(scope, receive, send)
            return
        if typ != "http":
            raise RuntimeError(f"Unsupported scope type {typ!r}")

        # Check sub-application mounts before any HTTP processing.
        path = scope.get("path", "")
        for prefix, mounted in self._mounts:
            if path == prefix or path.startswith(prefix + "/"):
                sub_path = path[len(prefix):] or "/"
                subscope = {
                    **scope,
                    "path": sub_path,
                    "root_path": scope.get("root_path", "") + prefix,
                }
                await mounted(subscope, receive, send)
                return

        # Expose the app on the scope so Request.app works.
        scope["app"] = self
        # Effective root path: ASGI server hint takes priority over config.
        scope.setdefault("root_path", self.root_path)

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
        # A response object (e.g. FileResponse) may raise before sending
        # any bytes; catch that and turn it into a proper error response.
        try:
            await response(send)
        except Exception as exc:
            err = await self._handle_exception(request, exc)
            await err(send)

        # Run background tasks AFTER the response has been fully sent.
        if request._background_tasks is not None:
            await request._background_tasks.run()

    async def _ws_dispatch(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """Dispatch a WebSocket connection to the matching @app.websocket handler."""
        from .websocket import WebSocket

        path = scope.get("path", "")
        for route in self.router.routes:
            if not route.meta.get("ws"):
                continue
            params = route.match(path)
            if params is None:
                continue
            ws = WebSocket(scope, receive, send)
            ws.path_params = params
            scope["app"] = self
            plan = self._ws_plans[id(route)]
            solved = SolvedDependencies(
                cache=dict(self._app_dep_cache),
                overrides=self.dependency_overrides,
            )
            try:
                kwargs = await resolve_args(plan, ws, solved)
                result = route.endpoint(**kwargs)
                if plan.is_async:
                    await result
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unhandled exception in WebSocket handler", exc_info=exc)
            finally:
                await solved.close()
            return

        # No matching WebSocket route — reject the connection.
        await send({"type": "websocket.close", "code": 4004})

    async def _dispatch(self, request: Request) -> Response:
        _start = time.perf_counter() if (self.access_log or self._request_hooks) else 0.0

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

        if self.access_log or self._request_hooks:
            ms = (time.perf_counter() - _start) * 1000
            if self.access_log:
                rid = f"[{request.request_id}] " if request.request_id else ""
                _access_logger.info(
                    "%s%s %s %d %.1fms", rid, request.method, request.path,
                    response.status_code, ms,
                )
            for hook in self._request_hooks:
                r = hook(request, response, ms)
                if hasattr(r, "__await__"):
                    await r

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
            if route.meta.get("ws"):
                continue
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
        # Prefix openapi_url with root_path for embedding in HTML templates.
        root_path = request.scope.get("root_path", "")
        full_openapi_url = root_path + (self.openapi_url or "")

        self._check_request_limits(request)

        # Built-in routes: serve to both GET and HEAD.
        if method in ("GET", "HEAD") and path == self.openapi_url:
            r = JSONResponse(self.openapi())
            if is_head: r.body = b""
            return r
        if self.docs_url and method in ("GET", "HEAD") and path == self.docs_url:
            r = HTMLResponse(_SWAGGER_HTML.format(title=self.title, openapi_url=full_openapi_url))
            if is_head: r.body = b""
            return r
        if self.redoc_url and method in ("GET", "HEAD") and path == self.redoc_url:
            r = HTMLResponse(_REDOC_HTML.format(title=self.title, openapi_url=full_openapi_url))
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
        # Seed the per-request cache with app-scoped dep values (copy so request
        # deps don't pollute the shared app cache across requests).
        solved = SolvedDependencies(
            cache=dict(self._app_dep_cache),
            overrides=self.dependency_overrides,
        )
        try:
            kwargs = await resolve_args(plan, request, solved)
            # Sync endpoints run in a thread pool to avoid blocking the event loop.
            if plan.is_async:
                result = await route.endpoint(**kwargs)
            else:
                result = await asyncio.to_thread(route.endpoint, **kwargs)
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

    def _error_response(
        self, status_code: int, detail: Any, headers: dict[str, str] | None = None,
        instance: str = "",
    ) -> JSONResponse:
        """Build an error response, using RFC 7807 format when problem_details=True."""
        if self.problem_details:
            try:
                title = HTTPStatus(status_code).phrase
            except ValueError:
                title = "Error"
            body: dict[str, Any] = {
                "type": "about:blank",
                "title": title,
                "status": status_code,
                "detail": detail if isinstance(detail, str) else str(detail),
            }
            if instance:
                body["instance"] = instance
            return JSONResponse(
                body, status_code=status_code, headers=headers,
                media_type="application/problem+json",
            )
        return JSONResponse({"detail": detail}, status_code=status_code, headers=headers)

    async def _handle_exception(self, request: Request, exc: Exception) -> Response:
        # User-registered handlers take priority (exact type, then MRO).
        for et in type(exc).__mro__:
            if et in self._exc_handlers:
                res = self._exc_handlers[et](request, exc)
                if hasattr(res, "__await__"):
                    res = await res
                return res
        if isinstance(exc, RequestValidationError):
            return self._error_response(422, exc.errors, instance=request.path)
        if isinstance(exc, PayloadTooLarge):
            return self._error_response(413, "Request body too large", instance=request.path)
        if isinstance(exc, HTTPException):
            return self._error_response(
                exc.status_code, exc.detail, headers=exc.headers, instance=request.path
            )
        if self.debug:
            raise exc
        logger.exception(
            "Unhandled exception during %s %s", request.method, request.path, exc_info=exc
        )
        return self._error_response(500, "Internal Server Error", instance=request.path)

    async def _resolve_app_deps(self) -> None:
        """Resolve app_dependencies once at startup; results cached for all requests."""
        from .params import build_plan, _resolve_dependency, _BodyCache
        from .dependencies import analyze_dependency

        solved = SolvedDependencies(
            cache=self._app_dep_cache,
            teardowns=self._app_dep_teardowns,
            overrides=self.dependency_overrides,
        )
        for dep in self._app_deps:
            node = analyze_dependency(dep, build_plan)
            await _resolve_dependency(node, None, _BodyCache(), solved, [])

    async def _lifespan(self, receive: Any, send: Any) -> None:
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                try:
                    if self._app_deps:
                        await self._resolve_app_deps()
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
                # Teardown app-scoped generator deps in LIFO order.
                for gen, is_async in reversed(self._app_dep_teardowns):
                    try:
                        if is_async: await gen.__anext__()
                        else: next(gen)
                    except (StopIteration, StopAsyncIteration):
                        pass
                self._app_dep_teardowns.clear()
                self._app_dep_cache.clear()
                await send({"type": "lifespan.shutdown.complete"})
                return
