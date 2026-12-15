import json
import pathlib
from typing import Any

import yaml

HTTP_METHODS = ("get", "put", "post", "delete", "patch")

SpecOperation = tuple[str, str, dict[str, Any]]


def load(path: pathlib.Path) -> dict[str, Any]:
    text = path.read_text()
    if path.suffix == ".json":
        return json.loads(text)
    return yaml.safe_load(text)


def operations(spec: dict[str, Any]) -> list[SpecOperation]:
    return [
        (method.upper(), path, op)
        for path, item in spec.get("paths", {}).items()
        for method, op in item.items()
        if method in HTTP_METHODS
    ]


def resolve(spec: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    """Inline `$ref`s and merge `allOf`; a ref already being expanded becomes a bare object."""
    return _resolve(spec, node, ())


def deref(spec: dict[str, Any], node: Any) -> dict[str, Any]:
    """`node` with its own `$ref` followed (not those inside it); {} for anything that isn't an object."""
    seen: set[str] = set()
    while isinstance(node, dict) and "$ref" in node and node["$ref"] not in seen:
        seen.add(node["$ref"])
        node = _lookup(spec, node["$ref"])
    return node if isinstance(node, dict) and "$ref" not in node else {}


def _resolve(spec: dict[str, Any], node: Any, stack: tuple[str, ...]) -> Any:
    if isinstance(node, list):
        return [_resolve(spec, item, stack) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        ref = node["$ref"]
        if ref in stack:
            return {"type": "object"}
        return _resolve(spec, _lookup(spec, ref), (*stack, ref))
    resolved = {key: _resolve(spec, value, stack) for key, value in node.items() if key != "allOf"}
    for part in node.get("allOf", []):
        resolved = _merge(resolved, _resolve(spec, part, stack))
    return resolved


def _lookup(spec: dict[str, Any], ref: str) -> Any:
    target: Any = spec
    for part in ref.removeprefix("#/").split("/"):
        target = target[part.replace("~1", "/").replace("~0", "~")]
    return target


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in extra.items():
        if key == "properties":
            merged[key] = {**merged.get(key, {}), **value}
        elif key == "required":
            merged[key] = [*merged.get(key, []), *(r for r in value if r not in merged.get(key, []))]
        else:
            merged.setdefault(key, value)
    return merged
