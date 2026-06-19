"""Routing: radix-tree-free, compiled-regex path matching with param extraction."""
from __future__ import annotations

import re
from typing import Any, Callable, Pattern

# Converters map path-param types to regex fragments + a coercion fn.
_CONVERTERS: dict[str, tuple[str, Callable[[str], Any]]] = {
    "str": (r"[^/]+", str),
    "int": (r"-?[0-9]+", int),
    "float": (r"[0-9]+(?:\.[0-9]+)?", float),
    "path": (r".+", str),
}

_PARAM_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)(?::([a-zA-Z]+))?\}")


def compile_path(path: str) -> tuple[Pattern[str], dict[str, Callable[[str], Any]]]:
    """Turn '/items/{id:int}' into a regex + converter map."""
    converters: dict[str, Callable[[str], Any]] = {}
    pattern = "^"
    last = 0
    for m in _PARAM_RE.finditer(path):
        pattern += re.escape(path[last : m.start()])
        name = m.group(1)
        kind = m.group(2) or "str"
        if kind not in _CONVERTERS:
            raise ValueError(f"Unknown path converter {kind!r} in {path!r}")
        frag, conv = _CONVERTERS[kind]
        pattern += f"(?P<{name}>{frag})"
        converters[name] = conv
        last = m.end()
    pattern += re.escape(path[last:]) + "$"
    return re.compile(pattern), converters


class Route:
    __slots__ = ("path", "methods", "endpoint", "pattern", "converters", "meta")

    def __init__(
        self,
        path: str,
        endpoint: Callable[..., Any],
        methods: list[str],
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.path = path
        self.endpoint = endpoint
        self.methods = {m.upper() for m in methods}
        self.pattern, self.converters = compile_path(path)
        self.meta = meta or {}

    def match(self, path: str) -> dict[str, Any] | None:
        m = self.pattern.match(path)
        if m is None:
            return None
        return {k: self.converters[k](v) for k, v in m.groupdict().items()}


class Router:
    def __init__(self) -> None:
        self.routes: list[Route] = []

    def add(
        self,
        path: str,
        endpoint: Callable[..., Any],
        methods: list[str],
        meta: dict[str, Any] | None = None,
    ) -> Route:
        route = Route(path, endpoint, methods, meta)
        self.routes.append(route)
        return route

    def resolve(self, method: str, path: str) -> tuple[Route, dict[str, Any]] | tuple[None, int]:
        allowed = False
        for route in self.routes:
            params = route.match(path)
            if params is not None:
                if method in route.methods:
                    return route, params
                allowed = True
        # 405 if path matched but method didn't; else 404.
        return None, (405 if allowed else 404)
