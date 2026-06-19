"""Signature introspection -> typed param binding with Pydantic validation + DI.

At registration we inspect each endpoint's signature ONCE and build a plan
(including the full dependency DAG, recursively). At request time we execute
the plan: no reflection on the hot path.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from enum import Enum
from typing import Annotated, Any, Callable, get_type_hints

from pydantic import BaseModel, Field as PydanticField, TypeAdapter, ValidationError

from .dependencies import (
    Depends,
    DependencyNode,
    SolvedDependencies,
    analyze_dependency,
)
from .exceptions import HTTPException
from .requests import PayloadTooLarge, Request


class ParamSource(str, Enum):
    PATH = "path"
    QUERY = "query"
    BODY = "body"
    HEADER = "header"
    COOKIE = "cookie"
    REQUEST = "request"
    DEPENDS = "depends"
    BACKGROUND_TASKS = "background_tasks"
    WEBSOCKET = "websocket"


class _Marker:
    """Base class for parameter source markers (Query, Path, Body, Header, Cookie)."""

    def __init__(
        self,
        default: Any,
        source: ParamSource,
        alias: str | None = None,
        *,
        gt: Any = None,
        ge: Any = None,
        lt: Any = None,
        le: Any = None,
        multiple_of: Any = None,
        min_length: int | None = None,
        max_length: int | None = None,
        pattern: str | None = None,
        strict: bool | None = None,
    ) -> None:
        self.default = default
        self.source = source
        self.alias = alias
        self.gt = gt
        self.ge = ge
        self.lt = lt
        self.le = le
        self.multiple_of = multiple_of
        self.min_length = min_length
        self.max_length = max_length
        self.pattern = pattern
        self.strict = strict

    def _field_kwargs(self) -> dict[str, Any]:
        """Return non-None constraint kwargs for Pydantic Field(...)."""
        kw: dict[str, Any] = {}
        for attr in ("gt", "ge", "lt", "le", "multiple_of", "min_length", "max_length", "pattern", "strict"):
            v = getattr(self, attr, None)
            if v is not None:
                kw[attr] = v
        return kw


class Query(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty, **kw: Any) -> None:
        super().__init__(default, ParamSource.QUERY, **kw)


class Path(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty, **kw: Any) -> None:
        super().__init__(default, ParamSource.PATH, **kw)


class Body(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty, **kw: Any) -> None:
        super().__init__(default, ParamSource.BODY, **kw)


class Header(_Marker):
    def __init__(
        self, default: Any = inspect.Parameter.empty, *, alias: str | None = None, **kw: Any
    ) -> None:
        super().__init__(default, ParamSource.HEADER, alias=alias, **kw)


class Cookie(_Marker):
    def __init__(
        self, default: Any = inspect.Parameter.empty, *, alias: str | None = None, **kw: Any
    ) -> None:
        super().__init__(default, ParamSource.COOKIE, alias=alias, **kw)


@dataclass(slots=True)
class FieldPlan:
    name: str
    source: ParamSource
    required: bool
    default: Any
    adapter: TypeAdapter | None
    is_model: bool
    alias: str | None = None
    dep: DependencyNode | None = None
    inject: bool = True  # False -> resolved for side effects but not passed to endpoint


@dataclass(slots=True)
class EndpointPlan:
    fields: list[FieldPlan]
    is_async: bool
    return_model: type[BaseModel] | None
    extra_responses: dict[int, dict] = field(default_factory=dict)


_PLAN_STACK: set[Callable[..., Any]] = set()


def build_plan(
    endpoint: Callable[..., Any], path_param_names: set[str] | None = None
) -> EndpointPlan:
    if path_param_names is None:
        path_param_names = set()

    sig = inspect.signature(endpoint)
    try:
        hints = get_type_hints(endpoint)
    except Exception:
        hints = {}
    # For callable class instances (e.g. security scheme objects), get_type_hints
    # may return class-level annotations rather than __call__ annotations, causing
    # method parameters to be missing.  Fall back to __call__ whenever any
    # signature parameter is absent from the resolved hints.
    if not all(p in hints for p in sig.parameters):
        call_method = getattr(type(endpoint), "__call__", None)
        if call_method is not None and call_method is not object.__call__:
            try:
                hints = get_type_hints(call_method)
            except Exception:
                pass
    fields: list[FieldPlan] = []

    for name, param in sig.parameters.items():
        annotation = hints.get(name, str)

        if isinstance(param.default, Depends):
            if param.default.dependency in _PLAN_STACK:
                raise RuntimeError(
                    f"Circular dependency detected at {param.default.dependency!r}"
                )
            _PLAN_STACK.add(param.default.dependency)
            try:
                node = analyze_dependency(param.default, build_plan)
            finally:
                _PLAN_STACK.discard(param.default.dependency)
            fields.append(
                FieldPlan(name, ParamSource.DEPENDS, True, None, None, False, dep=node)
            )
            continue

        if annotation is Request:
            fields.append(FieldPlan(name, ParamSource.REQUEST, True, None, None, False))
            continue

        # Lazy import to avoid circular imports; these are only set at registration time.
        from .background import BackgroundTasks
        if annotation is BackgroundTasks:
            fields.append(FieldPlan(name, ParamSource.BACKGROUND_TASKS, True, None, None, False))
            continue

        # WebSocket detection (lazy import).
        try:
            from .websocket import WebSocket as _WebSocket
            if annotation is _WebSocket:
                fields.append(FieldPlan(name, ParamSource.WEBSOCKET, True, None, None, False))
                continue
        except ImportError:
            pass

        marker = param.default if isinstance(param.default, _Marker) else None
        is_model = inspect.isclass(annotation) and issubclass(annotation, BaseModel)
        alias = getattr(marker, "alias", None)

        if marker is not None:
            source = marker.source
            default = marker.default
        elif name in path_param_names:
            source = ParamSource.PATH
            default = param.default
        elif is_model:
            source = ParamSource.BODY
            default = param.default
        else:
            source = ParamSource.QUERY
            default = param.default

        required = default is inspect.Parameter.empty

        # Apply per-field Pydantic constraints if the marker carries any.
        fkw = marker._field_kwargs() if marker else {}
        if fkw:
            ann: Any = Annotated[annotation, PydanticField(**fkw)]
        else:
            ann = annotation
        adapter = TypeAdapter(ann)

        fields.append(
            FieldPlan(name, source, required, default, adapter, is_model, alias)
        )

    return_model = hints.get("return")
    if not (inspect.isclass(return_model) and issubclass(return_model, BaseModel)):
        return_model = None

    # Detect async for plain functions AND callable class instances (e.g. security schemes).
    def _is_async(fn: Any) -> bool:
        if inspect.iscoroutinefunction(fn):
            return True
        call_method = getattr(type(fn), "__call__", None)
        return call_method is not None and call_method is not object.__call__ \
            and inspect.iscoroutinefunction(call_method)

    return EndpointPlan(
        fields=fields,
        is_async=_is_async(endpoint),
        return_model=return_model,
    )


class RequestValidationError(Exception):
    def __init__(self, errors: list[dict[str, Any]]) -> None:
        self.errors = errors
        super().__init__("Request validation failed")


class _BodyCache:
    __slots__ = ("value",)

    def __init__(self) -> None:
        self.value: Any = ...


async def _resolve_field(
    f: FieldPlan,
    request: Any,  # Request | WebSocket
    body: _BodyCache,
    solved: SolvedDependencies,
    errors: list[dict[str, Any]],
) -> Any:
    if f.source is ParamSource.REQUEST:
        return request

    if f.source is ParamSource.WEBSOCKET:
        return request  # WebSocket is passed as the "request" in _ws_dispatch

    if f.source is ParamSource.BACKGROUND_TASKS:
        # Lazily create the BackgroundTasks instance on first use.
        if request._background_tasks is None:
            from .background import BackgroundTasks
            request._background_tasks = BackgroundTasks()
        return request._background_tasks

    if f.source is ParamSource.DEPENDS:
        return await _resolve_dependency(f.dep, request, body, solved, errors)

    if f.source is ParamSource.PATH:
        raw = request.path_params.get(f.name, ...)
    elif f.source is ParamSource.QUERY:
        raw = request.query_params.get(f.name, ...)
    elif f.source is ParamSource.HEADER:
        key = (f.alias or f.name.replace("_", "-")).lower()
        raw = request.headers.get(key, ...)
    elif f.source is ParamSource.COOKIE:
        key = f.alias or f.name
        raw = request.cookies.get(key, ...)
    else:  # BODY
        if body.value is ...:
            try:
                body.value = await request.json()
            except (PayloadTooLarge, HTTPException):
                raise  # must surface as 413/400/408, not 422
            except Exception:
                body.value = None
        raw = body.value

    if raw is ...:
        if f.required:
            errors.append(
                {"loc": [f.source.value, f.name], "msg": "field required", "type": "missing"}
            )
            return ...
        return f.default

    try:
        return f.adapter.validate_python(raw)
    except ValidationError as e:
        for err in e.errors():
            loc = [f.source.value, f.name, *[str(x) for x in err["loc"]]]
            errors.append({"loc": loc, "msg": err["msg"], "type": err["type"]})
        return ...


async def _resolve_dependency(
    node: DependencyNode,
    request: Any,
    body: _BodyCache,
    solved: SolvedDependencies,
    errors: list[dict[str, Any]],
) -> Any:
    # Honor dependency override; cache under the ORIGINAL callable key so that
    # multiple references to the same dep share a single resolved value.
    cache_key = node.call
    if solved.overrides and cache_key in solved.overrides:
        node = analyze_dependency(
            Depends(solved.overrides[cache_key], use_cache=node.use_cache), build_plan
        )

    if node.use_cache and cache_key in solved.cache:
        return solved.cache[cache_key]

    kwargs: dict[str, Any] = {}
    for sub in node.plan.fields:
        val = await _resolve_field(sub, request, body, solved, errors)
        if val is ...:
            continue
        kwargs[sub.name] = val

    if errors:
        return ...

    result = node.call(**kwargs)

    if node.is_async_gen:
        agen = result
        value = await agen.__anext__()
        solved.teardowns.append((agen, True))
        result = value
    elif node.is_gen:
        gen = result
        value = next(gen)
        solved.teardowns.append((gen, False))
        result = value
    elif node.is_async:
        result = await result

    if node.use_cache:
        solved.cache[cache_key] = result
    return result


async def resolve_args(
    plan: EndpointPlan, request: Any, solved: SolvedDependencies
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    body = _BodyCache()

    for f in plan.fields:
        val = await _resolve_field(f, request, body, solved, errors)
        if val is ...:
            continue
        if f.inject:
            kwargs[f.name] = val

    if errors:
        raise RequestValidationError(errors)
    return kwargs
