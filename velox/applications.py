"""Velox: a lightweight, fast-startup ASGI framework with Pydantic + OpenAPI + DI."""
from __future__ import annotations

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
from .requests import HTMLResponse, JSONResponse, PayloadTooLarge, Request, Response
from .routing import Router, _PARAM_RE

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
        max_body_size: int | None = 2_000_000,
    ) -> None:
        self.title = title
        self.version = version
        self.description = description
        self.docs_url = docs_url
        self.redoc_url = redoc_url
        self.openapi_url = openapi_url
        self.max_body_size = max_body_size
        self.router = Router()
        self._plans: dict[int, EndpointPlan] = {}
        self._openapi_cache: dict[str, Any] | None = None
        self._startup: list[Callable[[], Any]] = []
        self._shutdown: list[Callable[[], Any]] = []
        self._middleware: list[Middleware] = []
        self._exc_handlers: dict[type, Callable[[Request, Exception], Any]] = {}
        # app-wide dependencies (e.g. global auth) — run for every route
        self.dependencies = dependencies or []

    # ---- registration ---------------------------------------------------
    def route(
        self, path: str, methods: list[str],
        dependencies: list[Depends] | None = None, **meta: Any,
    ) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            route = self.router.add(path, fn, methods, meta)
            param_names = {m.group(1) for m in _PARAM_RE.finditer(path)}
            plan = build_plan(fn, param_names)
            # Prepend app-level + route-level dependencies as extra fields.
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
                pairs, self.title, self.version, self.description
            )
        return self._openapi_cache

    # ---- ASGI -----------------------------------------------------------
    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        typ = scope["type"]
        if typ == "lifespan":
            await self._lifespan(receive, send); return
        if typ != "http":
            raise RuntimeError(f"Unsupported scope type {typ!r}")

        request = Request(scope, receive, max_body_size=self.max_body_size)
        response = await self._dispatch(request)
        await response(send)

    async def _dispatch(self, request: Request) -> Response:
        async def endpoint_handler(req: Request) -> Response:
            return await self._handle(req)

        handler = endpoint_handler
        for mw in reversed(self._middleware):
            handler = self._wrap(mw, handler)
        try:
            return await handler(request)
        except Exception as exc:  # noqa: BLE001
            return await self._handle_exception(request, exc)

    @staticmethod
    def _wrap(mw: Middleware, nxt):
        async def wrapped(req: Request) -> Response:
            return await mw(req, nxt)
        return wrapped

    async def _handle(self, request: Request) -> Response:
        path, method = request.path, request.method

        if method == "GET" and path == self.openapi_url:
            return JSONResponse(self.openapi())
        if self.docs_url and method == "GET" and path == self.docs_url:
            return HTMLResponse(_SWAGGER_HTML.format(title=self.title, openapi_url=self.openapi_url))
        if self.redoc_url and method == "GET" and path == self.redoc_url:
            return HTMLResponse(_REDOC_HTML.format(title=self.title, openapi_url=self.openapi_url))

        route, params_or_code = self.router.resolve(method, path)
        if route is None:
            code = params_or_code
            raise HTTPException(code)

        request.path_params = params_or_code
        plan = self._plans[id(route)]
        solved = SolvedDependencies()
        try:
            kwargs = await resolve_args(plan, request, solved)
            result = route.endpoint(**kwargs)
            if plan.is_async:
                result = await result
            return self._coerce(result, plan)
        finally:
            await solved.close()

    def _coerce(self, result: Any, plan: EndpointPlan) -> Response:
        if isinstance(result, Response):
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
        # Unhandled -> 500, and re-raise for server logs.
        raise exc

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
