"""Dependency injection.

Design goals:
- Resolved into the same one-time *plan* as ordinary params, so the request
  hot path stays reflection-free.
- Supports sub-dependencies (a dependency that itself declares dependencies),
  resolved as a DAG with per-request caching (same callable -> resolved once).
- Supports sync and async dependencies, and generator dependencies for
  setup/teardown (``yield``) like FastAPI's ``Depends`` with a finally block.
- Dependencies can themselves pull from path/query/body/Request, reusing the
  exact same param machinery as endpoints.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Callable


class Depends:
    """Marker placed as a parameter default: ``user = Depends(get_user)``."""

    __slots__ = ("dependency", "use_cache")

    def __init__(self, dependency: Callable[..., Any], *, use_cache: bool = True) -> None:
        self.dependency = dependency
        self.use_cache = use_cache


@dataclass(slots=True)
class DependencyNode:
    call: Callable[..., Any]
    # plan built lazily to avoid import cycle; see params.build_plan
    plan: Any
    use_cache: bool
    is_async: bool
    is_gen: bool
    is_async_gen: bool


def _check_callable(call: Any, checker: Callable[[Any], bool]) -> bool:
    """Check call or its __call__ method (handles callable class instances)."""
    if checker(call):
        return True
    call_method = getattr(type(call), "__call__", None)
    if call_method is not None and call_method is not object.__call__:
        return checker(call_method)
    return False


def analyze_dependency(dep: Depends, builder: Callable[..., Any]) -> DependencyNode:
    call = dep.dependency
    plan = builder(call)  # EndpointPlan, including nested Depends
    return DependencyNode(
        call=call,
        plan=plan,
        use_cache=dep.use_cache,
        is_async=_check_callable(call, inspect.iscoroutinefunction),
        is_gen=_check_callable(call, inspect.isgeneratorfunction),
        is_async_gen=_check_callable(call, inspect.isasyncgenfunction),
    )


@dataclass(slots=True)
class SolvedDependencies:
    """Per-request DI execution context. Tracks teardown for yield-deps."""

    cache: dict[Callable[..., Any], Any] = field(default_factory=dict)
    # (gen_object, is_async) pairs to finalize after the response.
    teardowns: list[tuple[Any, bool]] = field(default_factory=list)
    # Maps original callable -> replacement callable (for testing).
    overrides: dict[Callable[..., Any], Callable[..., Any]] = field(default_factory=dict)

    async def close(self, exc: BaseException | None = None) -> None:
        # Finalize in reverse order, LIFO, like a contextmanager stack.
        for gen, is_async in reversed(self.teardowns):
            try:
                if is_async:
                    await gen.__anext__()
                else:
                    next(gen)
            except (StopIteration, StopAsyncIteration):
                pass
        self.teardowns.clear()
