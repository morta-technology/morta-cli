import re
from typing import Any, Optional

from morta_cli import manifest as runtime
from morta_cli.build import naming, spec as spec_module

_SCALARS = {"string", "integer", "number", "boolean"}
_JSON = "application/json"
_MULTIPART = "multipart/form-data"


def generate(
    spec: dict[str, Any],
    names: dict[tuple[str, str], list[str]],
    previous: Optional[runtime.Manifest],
) -> runtime.Manifest:
    """Build the command manifest; version and release are filled in by the build entry point."""
    operations = [_operation(spec, method, path, op, names) for method, path, op in spec_module.operations(spec)]
    _check_unique(operations)
    _move_fallbacks_out_of_the_way(operations)
    _add_aliases(operations, previous)
    manifest = runtime.Manifest(version="", release="", operations=operations)
    manifest.groups()
    return manifest


def flag_name(name: str) -> str:
    return "--" + re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name).replace("_", "-").lower()


def _operation(
    spec: dict[str, Any],
    method: str,
    path: str,
    op: dict[str, Any],
    names: dict[tuple[str, str], list[str]],
) -> runtime.Operation:
    operation_id = op.get("operationId", "")
    command, is_fallback = naming.command_path(names, method, path, operation_id)
    params = _params(spec, path, op, (spec.get("paths") or {}).get(path) or {})
    body = _body(spec, op.get("requestBody"))
    taken = {p.flag for p in params}
    body_fields = [f for f in _body_fields(body["schema"]) if f.flag not in taken]
    paging = _paging({p.name for p in params if p.location == "query"})
    return runtime.Operation(
        command=command,
        method=method,
        path=path,
        operation_id=operation_id,
        summary=op.get("summary", ""),
        description=op.get("description", ""),
        params=params,
        body_fields=body_fields,
        body_schema=body["schema"],
        body_required=body["required"],
        multipart=body["multipart"],
        paging=paging,
        destructive=_destructive(method, command),
        aliases=[],
        fallback_name=is_fallback,
        tags=list(op.get("tags", [])),
        lists=paging is None and _lists(spec, method, op),
    )


def _lists(spec: dict[str, Any], method: str, op: dict[str, Any]) -> bool:
    """Whether a GET answers with a whole list in one response: its 200's JSON `data` (or the body) is an array."""
    if method != "GET":
        return False
    ok = spec_module.deref(spec, (op.get("responses") or {}).get("200"))
    schema = spec_module.deref(spec, ((ok.get("content") or {}).get(_JSON) or {}).get("schema"))
    if schema.get("type") != "array":
        schema = spec_module.deref(spec, (schema.get("properties") or {}).get("data"))
    return schema.get("type") == "array"


def _params(spec: dict[str, Any], path: str, op: dict[str, Any], item: dict[str, Any]) -> list[runtime.Param]:
    """The operation's path and query parameters, with any its path item declares for every operation under it
    (one the operation declares again, by name and location, is the operation's)."""
    own = [spec_module.resolve(spec, p) for p in op.get("parameters", [])]
    shared = [spec_module.resolve(spec, p) for p in item.get("parameters", [])]
    redeclared = {(p.get("in"), p.get("name")) for p in own}
    declared = [p for p in shared if (p.get("in"), p.get("name")) not in redeclared] + own
    declared = [p for p in declared if p.get("in") in ("path", "query")]
    by_name = {(p["in"], p["name"]): p for p in declared}
    path_names = re.findall(r"\{([^}]+)\}", path)
    ordered = [by_name[("path", n)] for n in path_names if ("path", n) in by_name]
    ordered += [p for p in declared if p["in"] == "query"]
    return [_param(p) for p in ordered]


def _param(raw: dict[str, Any]) -> runtime.Param:
    schema = raw.get("schema", {})
    is_array = schema_type(schema) == "array"
    value_schema = schema.get("items", {}) if is_array else schema
    return runtime.Param(
        name=raw["name"],
        flag=flag_name(raw["name"]),
        location=raw["in"],
        type=schema_type(value_schema) or "string",
        required=raw["in"] == "path" or bool(raw.get("required", False)),
        description=raw.get("description", ""),
        enum=_enum(value_schema),
        is_array=is_array,
    )


def _body(spec: dict[str, Any], request_body: Optional[dict[str, Any]]) -> dict[str, Any]:
    empty: dict[str, Any] = {"schema": None, "required": False, "multipart": False}
    if not request_body:
        return empty
    resolved = spec_module.resolve(spec, request_body)
    content = resolved.get("content", {})
    if not content:
        return empty
    media = _JSON if _JSON in content else next(iter(content))
    return {
        "schema": content[media].get("schema"),
        "required": bool(resolved.get("required", False)),
        "multipart": media == _MULTIPART,
    }


def _body_fields(schema: Optional[dict[str, Any]]) -> list[runtime.BodyField]:
    if not schema:
        return []
    required = set(schema.get("required", []))
    fields = []
    for name, prop in schema.get("properties", {}).items():
        kind = schema_type(prop)
        if kind not in _SCALARS or prop.get("format") == "binary":
            continue
        fields.append(
            runtime.BodyField(
                name=name,
                flag=flag_name(name),
                type=kind,
                required=name in required,
                description=prop.get("description", ""),
                enum=_enum(prop),
            )
        )
    return fields


def schema_type(schema: dict[str, Any]) -> Optional[str]:
    """A schema's type, the non-null one of a nullable type list (`["string", "null"]` is a string)."""
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    return kind


def _enum(schema: dict[str, Any]) -> Optional[list[str]]:
    values = schema.get("enum")
    if not values or schema_type(schema) not in ("string", "integer", "number"):
        return None
    return [str(v) for v in values]


def _paging(query: set[str]) -> Optional[runtime.Paging]:
    if "next_page_token" in query:
        return "token"
    if "nextPageToken" in query:
        return "nextPageToken"
    if "page" in query and "size" in query:
        return "page_size"
    if "page" in query and "perPage" in query:
        return "page_perpage"
    return None


def _destructive(method: str, command: list[str]) -> bool:
    return method == "DELETE" or command[-1] == "truncate" or command[-1].startswith(("remove", "revoke"))


def _check_unique(operations: list[runtime.Operation]) -> None:
    seen: dict[tuple[str, ...], str] = {}
    for op in operations:
        key = tuple(op.command)
        if key in seen:
            raise ValueError(
                f"`{' '.join(op.command)}` names both {seen[key]} and {op.method} {op.path}; "
                "give one a different name in sdk/generator.yml"
            )
        seen[key] = f"{op.method} {op.path}"


def _move_fallbacks_out_of_the_way(operations: list[runtime.Operation]) -> None:
    """A fallback name under another command (`document export create` beside `document export`) is joined with hyphens."""
    commands = {tuple(op.command) for op in operations}
    for op in operations:
        if not op.fallback_name:
            continue
        for length in range(1, len(op.command)):
            if tuple(op.command[:length]) in commands:
                op.command = [*op.command[: length - 1], "-".join(op.command[length - 1 :])]
                break


def _add_aliases(operations: list[runtime.Operation], previous: Optional[runtime.Manifest]) -> None:
    claimed = {tuple(op.command[:length]) for op in operations for length in range(1, len(op.command) + 1)}
    before = {(op.method, op.path): op for op in previous.operations} if previous else {}
    for op in operations:
        candidates: list[list[str]] = []
        if op.command[-1] == "retrieve":
            candidates.append([*op.command[:-1], "get"])
        old = before.get((op.method, op.path))
        if old:
            candidates += [*old.aliases, old.command]
        for alias in candidates:
            if tuple(alias) not in claimed:
                op.aliases.append(alias)
                claimed.add(tuple(alias))
