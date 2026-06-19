"""BackgroundTasks: run callables after the HTTP response has been sent."""
from __future__ import annotations

import inspect
import logging
from typing import Any, Callable

logger = logging.getLogger("velox.background")


class BackgroundTasks:
    """Collect callables to execute after the response is fully sent.

    Usage inside an endpoint::

        @app.post("/email")
        async def send(background_tasks: BackgroundTasks, email: str) -> dict:
            background_tasks.add_task(send_email, email)
            return {"status": "queued"}
    """

    def __init__(self) -> None:
        self._tasks: list[tuple[Callable[..., Any], tuple[Any, ...], dict[str, Any]]] = []

    def add_task(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        """Enqueue *fn* to be called with *args* and *kwargs* after the response."""
        self._tasks.append((fn, args, kwargs))

    async def run(self) -> None:
        """Execute all enqueued tasks in order; exceptions are logged, not re-raised."""
        for fn, args, kw in self._tasks:
            try:
                result = fn(*args, **kw)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("Background task %r failed", fn)
        self._tasks.clear()
