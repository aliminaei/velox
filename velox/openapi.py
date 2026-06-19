"""Generate an OpenAPI 3.1 document by introspecting registered routes."""
from __future__ import annotations

from typing import Any

from pydantic import TypeAdapter

from .params import EndpointPlan, ParamSource
from .routing import Route, _PARAM_RE

# Parameters documented in-line (not as body).
_INLINE_SOURCES = frozenset((ParamSource.PATH, ParamSource.QUERY, ParamSource.HEADER, ParamSource.COOKIE))

_HTTP_VALIDATION_ERROR_SCHEMA: dict[str, Any] = {
    "title": "HTTPValidationError",
    "type": "object",
    "properties": {
        "detail": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "loc": {
                        "type": "array",
                        "items": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
                    },
                    "msg": {"type": "string"},
                    "type": {"type": "string"},
                },
                "required": ["loc", "msg", "type"],
            },
        }
    },
}


def _openapi_path(path: str) -> str:
    # '/items/{id:int}' -> '/items/{id}'
    return _PARAM_RE.sub(lambda m: "{" + m.group(1) + "}", path)


def _humanize(name: str) -> str:
    """'create_user' -> 'Create User'."""
    return name.replace("_", " ").title()


def _path_slug(path: str) -> str:
    """'/items/{id}/sub' -> 'items_id_sub'."""
    return (
        path.replace("/", "_")
        .replace("{", "")
        .replace("}", "")
        .strip("_")
    )


def build_openapi(
    routes: list[tuple[Route, EndpointPlan]],
    title: str,
    version: str,
    description: str = "",
    security_schemes: dict[str, Any] | None = None,
    servers: list[dict[str, Any]] | None = None,
    contact: dict[str, Any] | None = None,
    license_info: dict[str, Any] | None = None,
    tags_metadata: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    paths: dict[str, Any] = {}
    components: dict[str, Any] = {
        "schemas": {"HTTPValidationError": _HTTP_VALIDATION_ERROR_SCHEMA}
    }
    if security_schemes:
        components["securitySchemes"] = security_schemes

    def register_schema(adapter: TypeAdapter, name: str) -> dict[str, Any]:
        schema = adapter.json_schema(ref_template="#/components/schemas/{model}")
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
            has_required_validation_field = False

            for f in plan.fields:
                if f.source in _INLINE_SOURCES:
                    schema = f.adapter.json_schema() if f.adapter else {"type": "string"}
                    schema.pop("$defs", None)
                    name_key = f.alias or f.name
                    params_doc.append(
                        {
                            "name": name_key,
                            "in": f.source.value,
                            "required": f.required or f.source is ParamSource.PATH,
                            "schema": schema,
                        }
                    )
                    if f.required:
                        has_required_validation_field = True
                elif f.source is ParamSource.BODY and f.adapter is not None:
                    ref = register_schema(f.adapter, _title_of(f.adapter, f.name))
                    request_body = {
                        "required": f.required,
                        "content": {"application/json": {"schema": ref}},
                    }
                    if f.required:
                        has_required_validation_field = True

            # Build responses dict.
            response_description = route.meta.get("response_description", "Successful Response")
            responses: dict[str, Any] = {
                "200": {"description": response_description}
            }
            if plan.return_model is not None:
                ra = TypeAdapter(plan.return_model)
                ref = register_schema(ra, plan.return_model.__name__)
                responses["200"]["content"] = {"application/json": {"schema": ref}}

            # 422 with HTTPValidationError reference.
            if has_required_validation_field:
                responses["422"] = {
                    "description": "Validation Error",
                    "content": {
                        "application/json": {
                            "schema": {"$ref": "#/components/schemas/HTTPValidationError"}
                        }
                    },
                }

            # Merge extra_responses from the route decorator.
            for status_code, resp_meta in (plan.extra_responses or {}).items():
                key = str(status_code)
                entry: dict[str, Any] = {"description": resp_meta.get("description", "")}
                model = resp_meta.get("model")
                if model is not None:
                    ra2 = TypeAdapter(model)
                    ref2 = register_schema(ra2, model.__name__)
                    ct = resp_meta.get("content_type", "application/json")
                    entry["content"] = {ct: {"schema": ref2}}
                responses[key] = entry

            fn_name = route.endpoint.__name__
            slug = _path_slug(oapath)
            op_id = f"{method.lower()}_{slug}_{fn_name}" if slug else f"{method.lower()}_{fn_name}"

            op: dict[str, Any] = {
                "summary": route.meta.get("summary") or _humanize(fn_name),
                "operationId": op_id,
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

    info: dict[str, Any] = {"title": title, "version": version}
    if description:
        info["description"] = description
    if contact:
        info["contact"] = contact
    if license_info:
        info["license"] = license_info

    doc: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": info,
        "paths": paths,
    }
    if servers:
        doc["servers"] = servers
    if tags_metadata:
        doc["tags"] = tags_metadata
    if components["schemas"] or components.get("securitySchemes"):
        doc["components"] = components
    return doc


def _title_of(adapter: TypeAdapter, fallback: str) -> str:
    core = getattr(adapter, "_type", None)
    return getattr(core, "__name__", fallback)
