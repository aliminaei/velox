# Contributing to Velox

Thanks for your interest. Velox is an early-stage experiment (see the status
note in the README), so contributions, bug reports, and design feedback are all
welcome — especially around correctness and edge cases.

## Development setup

```bash
git clone https://github.com/gr4vy/velox
cd velox
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,serve]"
```

## Running tests

```bash
pytest                              # quick run
pytest --cov=velox --cov-report=term-missing   # with coverage
```

CI requires coverage to stay at or above 90% and `pip-audit` to pass.

## Guidelines

- Add tests for any behaviour change. The test suite is the contract.
- Keep the dependency footprint minimal — a core goal of the project is a small
  install and attack surface. New runtime dependencies need a strong rationale.
- Match the existing style: type hints everywhere, `__slots__` on hot-path
  objects, one-time introspection at registration rather than per-request.
- Run `pytest` and `pip-audit` before opening a PR.

## Reporting security issues

Please do not open public issues for security vulnerabilities. See SECURITY.md.
