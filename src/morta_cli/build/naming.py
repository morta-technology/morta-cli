import pathlib
from typing import Any

import yaml

_VERBS = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}


def load_names(generator_yml: pathlib.Path) -> dict[tuple[str, str], list[str]]:
    resources = yaml.safe_load(generator_yml.read_text()).get("resources", {})
    names: dict[tuple[str, str], list[str]] = {}
    _walk(resources, [], names)
    return names


def _walk(resources: dict[str, Any], prefix: list[str], names: dict[tuple[str, str], list[str]]) -> None:
    for resource, body in resources.items():
        path = [*prefix, _kebab(resource)]
        for method_name, target in ((body or {}).get("methods") or {}).items():
            endpoint = target["endpoint"] if isinstance(target, dict) else target
            verb, route = endpoint.split(None, 1)
            names[(verb.upper(), route.strip())] = [*path, _kebab(method_name)]
        _walk((body or {}).get("subresources") or {}, path, names)


def fallback_name(method: str, path: str, operation_id: str) -> list[str]:
    segments = [s for s in path.strip("/").split("/") if s != "v1"]
    static = [_kebab(s) for s in segments if not _is_param(s)]
    trailing_param = bool(segments) and _is_param(segments[-1])
    if method.upper() == "GET":
        verb = "get" if trailing_param else "list"
    else:
        verb = _VERBS[method.upper()]
    return [*static, verb]


def command_path(
    names: dict[tuple[str, str], list[str]], method: str, path: str, operation_id: str
) -> tuple[list[str], bool]:
    named = names.get((method.upper(), path))
    if named is not None:
        return named, False
    return fallback_name(method, path, operation_id), True


def _is_param(segment: str) -> bool:
    return segment.startswith("{") and segment.endswith("}")


def _kebab(name: str) -> str:
    return name.replace("_", "-")
