"""Backward-compatible re-export shim.

All existing async test files import ``TestClient`` from this module.
They use ``async def`` tests and ``await client.get(...)`` — so we
re-export ``AsyncTestClient`` under the ``TestClient`` name.
"""
from velox.testing import AsyncTestClient as TestClient, ClientResponse, LifespanRunner  # noqa: F401
