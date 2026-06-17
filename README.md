# Velox

A lightweight, fast-startup ASGI web framework with Pydantic validation,
dependency injection, and automatic OpenAPI docs. FastAPI-like ergonomics,
built from scratch with **one runtime dependency (Pydantic)** — no Starlette,
no anyio.

> **Status: experimental (alpha).** Velox is an early-stage project, not a
> battle-tested framework. It has a real test suite (58 tests, ~97% coverage)
> but has *not* had an independent security audit and has not run production
> traffic. Treat it as something to learn from, experiment with, and contribute
> to — not yet as a FastAPI replacement for critical systems. Feedback and PRs
> welcome.

## Why Velox exists

FastAPI is excellent, but for scale-to-zero / serverless deployments two costs
bite: older releases accumulated CVEs, and the full stack (FastAPI + Starlette
+ anyio + transitive deps) inflates cold start and memory — and every cold
invocation pays the import tax. Velox keeps what makes FastAPI productive and
drops the weight by building directly on the ASGI spec with only Pydantic
underneath.

## FastAPI feature parity

| FastAPI advantage | Velox |
|---|---|
| **Performance** (ASGI, async throughout) | Native ASGI 3, async end to end, runs under uvicorn/granian/hypercorn |
| **Automatic data validation** (Pydantic) | Pydantic `TypeAdapter` for path, query, header, and body params |
| **Automatic interactive docs** | OpenAPI 3.1 at `/openapi.json`, Swagger UI at `/docs`, ReDoc at `/redoc` |
| **Type-hint driven** | Plain Python type hints drive everything; mypy/editor friendly |
| **Less code** | One type declaration → validation + docs + serialization |
| **Dependency injection** | `Depends`, sub-dependency DAG, per-request caching, `yield` setup/teardown, app- & route-level deps |
| **Standards-based** | OpenAPI 3.1 + JSON Schema via Pydantic |

Plus: middleware, `HTTPException`, custom exception handlers, lifespan hooks,
and a request body size limit on by default.

## Benchmarks (and how to read them)

Measured on one machine, 50-route app with DI enabled, average of 5 cold
processes. **These are framework-overhead microbenchmarks, not end-to-end
load tests** — real throughput depends on your ASGI server, workload, and
network. They are useful for comparing import/validation cost, not for
predicting production RPS.

| | FastAPI | Velox |
|---|---|---|
| Cold start (import + build + openapi) | ~360 ms | ~160 ms |
| Peak RSS | ~42 MB | ~31 MB |
| In-process req (validate+DI+serialize) | — | ~22 µs/req |

Velox's own import is ~38 ms; the rest is Pydantic, which you pay for either
way. There is no Starlette/anyio to load, which is where much of FastAPI's
extra startup and memory goes.

### Dependency footprint

A clean install pulls in only Pydantic's tree:

```
velox, pydantic, pydantic_core, annotated-types, typing_extensions, typing-inspection
```

`pip-audit` reports **zero known vulnerabilities** in that set at time of
writing. Fewer transitive packages means a smaller supply-chain surface — but
this is a smaller attack surface, not a security guarantee. See SECURITY.md.

## Install

```bash
pip install -e ".[serve]"     # 'serve' adds uvicorn
pip install -e ".[dev]"       # tests + pip-audit
```

## Quickstart

```python
from velox import Velox, Depends, HTTPException, Header
from pydantic import BaseModel, Field

app = Velox(title="My API", version="1.0.0")

class Item(BaseModel):
    name: str
    price: float = Field(gt=0)

def current_user(token: str = Header(alias="x-token")) -> dict:
    if token != "secret":
        raise HTTPException(401, "invalid token")
    return {"user": "ali"}

@app.post("/items/{cat:int}", tags=["items"])
async def create(cat: int, item: Item, user: dict = Depends(current_user)) -> dict:
    """Create an item in a category."""
    return {"cat": cat, "item": item.model_dump(), "by": user["user"]}
```

```bash
uvicorn myapp:app     # docs at /docs and /redoc
```

## Dependency injection

```python
# Sub-dependencies form a DAG; each callable resolves at most once per request.
def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["user"] != "ali":
        raise HTTPException(403)
    return {**user, "role": "admin"}

# yield dependencies: teardown runs after the response, in finally, LIFO —
# including when the handler raises (covered by tests).
async def get_db():
    conn = await open_conn()
    try:
        yield conn
    finally:
        await conn.close()

# App-wide or per-route gates:
app = Velox(dependencies=[Depends(current_user)])

@app.get("/admin", dependencies=[Depends(require_admin)])
async def view() -> dict: ...
```

## Parameter binding

Velox infers each argument's source from the signature:

- name matches a `{param}` in the path → **path** (typed via `{name:int}`)
- `BaseModel` type → **JSON body**
- `Depends(...)` default → **dependency**
- `Header(...)` default → **header** (alias supported)
- type is `Request` → the raw request is injected
- otherwise → **query**

Explicit markers: `Query()`, `Path()`, `Body()`, `Header(alias=...)`.
Path converters: `str`, `int`, `float`, `path`.

## Middleware & error handling

```python
@app.middleware
async def timing(request, call_next):
    resp = await call_next(request)
    resp.raw_headers["x-server"] = "velox"
    return resp

@app.exception_handler(ValueError)
def on_value_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)
```

## Configuration

```python
Velox(
    title="My API",
    version="1.0.0",
    docs_url="/docs",          # set None to disable
    redoc_url="/redoc",        # set None to disable
    openapi_url="/openapi.json",
    dependencies=[...],        # app-wide dependencies
    max_body_size=2_000_000,   # bytes; None to disable (not recommended)
)
```

## Development

```bash
pip install -e ".[dev,serve]"
pytest --cov=velox --cov-report=term-missing
pip-audit
```

## Design notes

- **One-time introspection.** Each endpoint's signature and its full dependency
  DAG are analyzed once at registration into a flat plan. The request path
  executes the plan with no `inspect`/`get_type_hints` calls.
- **OpenAPI cached**, invalidated only when a route is added.
- **Single dependency** keeps install size, cold start, and supply-chain
  surface small.

## Known limitations

- No `WebSocket` support yet (HTTP only).
- No background tasks, form/multipart parsing, or static file serving.
- Body parsing is JSON-only.
- Not security-audited; see SECURITY.md before any production use.

## License

MIT — see LICENSE.
