"""Signature introspection -> typed param binding with Pydantic validation + DI.

At registration we inspect each endpoint's signature ONCE and build a plan
(including the full dependency DAG, recursively). At request time we execute
the plan: no reflection on the hot path.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, get_type_hints

from pydantic import BaseModel, TypeAdapter, ValidationError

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
    REQUEST = "request"
    DEPENDS = "depends"


class _Marker:
    __slots__ = ("default", "source", "alias")

    def __init__(self, default: Any, source: ParamSource, alias: str | None = None) -> None:
        self.default = default
        self.source = source
        self.alias = alias


class Query(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty) -> None:
        super().__init__(default, ParamSource.QUERY)


class Path(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty) -> None:
        super().__init__(default, ParamSource.PATH)


class Body(_Marker):
    def __init__(self, default: Any = inspect.Parameter.empty) -> None:
        super().__init__(default, ParamSource.BODY)


class Header(_Marker):
    def __init__(
        self, default: Any = inspect.Parameter.empty, *, alias: str | None = None
    ) -> None:
        super().__init__(default, ParamSource.HEADER, alias)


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
        adapter = TypeAdapter(annotation)
        fields.append(
            FieldPlan(name, source, required, default, adapter, is_model, alias)
        )

    return_model = hints.get("return")
    if not (inspect.isclass(return_model) and issubclass(return_model, BaseModel)):
        return_model = None

    return EndpointPlan(
        fields=fields,
        is_async=inspect.iscoroutinefunction(endpoint),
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
    request: Request,
    body: _BodyCache,
    solved: SolvedDependencies,
    errors: list[dict[str, Any]],
) -> Any:
    if f.source is ParamSource.REQUEST:
        return request

    if f.source is ParamSource.DEPENDS:
        return await _resolve_dependency(f.dep, request, body, solved, errors)

    if f.source is ParamSource.PATH:
        raw = request.path_params.get(f.name, ...)
    elif f.source is ParamSource.QUERY:
        raw = request.query_params.get(f.name, ...)
    elif f.source is ParamSource.HEADER:
        key = (f.alias or f.name.replace("_", "-")).lower()
        raw = request.headers.get(key, ...)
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
    request: Request,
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
    plan: EndpointPlan, request: Request, solved: SolvedDependencies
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
