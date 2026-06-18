"""Generate an OpenAPI 3.1 document by introspecting registered routes."""
from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter

from .params import EndpointPlan, ParamSource
from .routing import Route, _PARAM_RE


def _openapi_path(path: str) -> str:
    # '/items/{id:int}' -> '/items/{id}'
    return _PARAM_RE.sub(lambda m: "{" + m.group(1) + "}", path)


def build_openapi(
    routes: list[tuple[Route, EndpointPlan]],
    title: str,
    version: str,
    description: str = "",
    security_schemes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    components: dict[str, Any] = {"schemas": {}}
    if security_schemes:
        components["securitySchemes"] = security_schemes

    def register_schema(adapter: TypeAdapter, name: str) -> dict[str, Any]:
        schema = adapter.json_schema(
            ref_template="#/components/schemas/{model}"
        )
        defs = schema.pop("$defs", {})
        components["schemas"].update(defs)
        if "title" in schema or schema.get("type") == "object":
            components["schemas"][name] = schema
            return {"$ref": f"#/components/schemas/{name}"}
        return schema

    for route, plan in routes:
        if route.meta.get("include_in_schema") is False:
            continue
        oapath = _openapi_path(route.path)
        path_item = paths.setdefault(oapath, {})

        for method in sorted(route.methods):
            if method in ("HEAD", "OPTIONS"):
                continue
            params_doc: list[dict[str, Any]] = []
            request_body: dict[str, Any] | None = None

            for f in plan.fields:
                if f.source in (ParamSource.PATH, ParamSource.QUERY):
                    schema = f.adapter.json_schema() if f.adapter else {"type": "string"}
                    schema.pop("$defs", None)
                    params_doc.append(
                        {
                            "name": f.name,
                            "in": f.source.value,
                            "required": f.required or f.source is ParamSource.PATH,
                            "schema": schema,
                        }
                    )
                elif f.source is ParamSource.BODY and f.adapter is not None:
                    ref = register_schema(f.adapter, _title_of(f.adapter, f.name))
                    request_body = {
                        "required": f.required,
                        "content": {"application/json": {"schema": ref}},
                    }

            responses: dict[str, Any] = {
                "200": {"description": "Successful Response"}
            }
            if plan.return_model is not None:
                ra = TypeAdapter(plan.return_model)
                ref = register_schema(ra, plan.return_model.__name__)
                responses["200"]["content"] = {"application/json": {"schema": ref}}
            if any(f.required for f in plan.fields if f.source != ParamSource.REQUEST):
                responses["422"] = {"description": "Validation Error"}

            op: dict[str, Any] = {
                "summary": route.meta.get("summary") or route.endpoint.__name__,
                "operationId": f"{method.lower()}_{route.endpoint.__name__}",
                "responses": responses,
            }
            if route.meta.get("tags"):
                op["tags"] = route.meta["tags"]
            if route.endpoint.__doc__:
                op["description"] = route.endpoint.__doc__.strip()
            if params_doc:
                op["parameters"] = params_doc
            if request_body is not None:
                op["requestBody"] = request_body
            if route.meta.get("security") is not None:
                op["security"] = route.meta["security"]
            if route.meta.get("deprecated"):
                op["deprecated"] = True

            path_item[method.lower()] = op

    doc: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {"title": title, "version": version},
        "paths": paths,
    }
    if description:
        doc["info"]["description"] = description
    if components["schemas"] or components.get("securitySchemes"):
        doc["components"] = components
    return doc


def _title_of(adapter: TypeAdapter, fallback: str) -> str:
    core = getattr(adapter, "_type", None)
    return getattr(core, "__name__", fallback)
