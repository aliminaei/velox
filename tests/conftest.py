import pytest

# Run all async tests automatically without per-test markers.
pytest_plugins = ()


def pytest_configure(config):
    config.addinivalue_line("markers", "asyncio: async test")
