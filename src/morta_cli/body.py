import json
import pathlib
import sys
from typing import Any

from morta_cli import errors, urls
from morta_cli.manifest import Operation


def _read_data_arg(arg: str) -> str:
    if arg == "-":
        return sys.stdin.read()
    if not arg.startswith("@"):
        return arg
    path = pathlib.Path(arg[1:]).expanduser()
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise errors.CliError("usage", 2, f"--data file not found: {path}") from None
    except (OSError, UnicodeDecodeError) as exc:
        raise errors.CliError("usage", 2, f"Couldn't read --data file {path}: {exc}") from exc


def _parse(arg: str) -> Any:
    text = _read_data_arg(arg)
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise errors.CliError(
            "validation",
            8,
            f"--data isn't valid JSON: {exc.msg} at line {exc.lineno}, column {exc.colno}",
            hint='Pass a JSON object such as \'{"name": "Site A"}\', @file.json, or - for stdin',
        ) from exc


def _id_param(key: str) -> str | None:
    """The ID parameter a JSON key holds: `projectId` a hub_id, `tableIds` a list of table_ids; else None."""
    return urls.id_param_of_field(key) or (urls.id_param_of_field(key[:-1]) if key.endswith("Ids") else None)


def _holds_ids(key: str, value: Any) -> bool:
    return bool(_id_param(key)) and (
        isinstance(value, str) or (isinstance(value, list) and all(isinstance(each, str) for each in value))
    )


def link_to_id(key: str, value: Any) -> Any:
    """`value` with a Morta link swapped for the ID when `key` holds an ID (`projectId`) or a list of them
    (`viewIds`), as path arguments are; anything else as written. Shared by the field flags and `--data`."""
    param = _id_param(key)
    if param is None or not _holds_ids(key, value):
        return value
    if isinstance(value, str):
        return urls.resolve_id(param, value)
    return [urls.resolve_id(param, each) for each in value]


def _alternatives(schema: Any) -> list[dict[str, Any]]:
    """`schema` and the schemas it may be (`anyOf`, `oneOf`, `allOf`), flattened."""
    if not isinstance(schema, dict):
        return []
    found = [schema]
    for key in ("anyOf", "oneOf", "allOf"):
        for each in schema.get(key) or []:
            found += _alternatives(each)
    return found


def links_to_ids(value: Any, schema: Any) -> Any:
    """`value` with each Morta link under an ID key the request's schema declares (`projectId`, `sourceTableId`,
    `viewIds`, at any depth) swapped for the ID that key wants, as the ID flags and path arguments do. Only keys the
    schema names count: an object whose keys are the user's own, such as a row's `rowData` keyed by column name,
    is left as written, so a column called `projectId` keeps its link. So is every other value: a link held in a
    cell or a description stays a link."""
    options = _alternatives(schema)
    if isinstance(value, list):
        items = [option["items"] for option in options if isinstance(option.get("items"), dict)]
        return [links_to_ids(item, {"anyOf": items}) for item in value] if items else value
    if not isinstance(value, dict):
        return value
    declared: dict[str, Any] = {}
    for option in options:
        for key, field in (option.get("properties") or {}).items():
            declared.setdefault(key, {"anyOf": []})["anyOf"].append(field)
    resolved: dict[str, Any] = {}
    for key, item in value.items():
        if key not in declared:
            resolved[key] = item
        elif _holds_ids(key, item):
            resolved[key] = link_to_id(key, item)
        else:
            resolved[key] = links_to_ids(item, declared[key])
    return resolved


def required_fields(op: Operation) -> list[str]:
    """Names of the body fields the API needs, whether they are given as flags or in --data."""
    declared = (op.body_schema or {}).get("required", [])
    return list(dict.fromkeys([*declared, *(f.name for f in op.body_fields if f.required)]))


def _missing_error(op: Operation, missing: list[str]) -> errors.CliError:
    flags = {f.name: f.flag for f in op.body_fields}
    names = ", ".join(flags.get(name, name) for name in missing)
    if not missing:
        return errors.CliError("validation", 8, "This command needs a JSON request body", hint="Pass it with --data")
    return errors.CliError(
        "validation",
        8,
        f"Missing required field{'s' if len(missing) > 1 else ''}: {names}",
        hint="Pass them as flags, or include them in --data",
    )


def build(op: Operation, data_arg: str | None, field_values: dict[str, Any]) -> Any:
    """The JSON body to send: `--data` overlaid with the field flags (flags win), checked for required fields."""
    given = {name: value for name, value in field_values.items() if value is not None}
    payload = links_to_ids(_parse(data_arg), op.body_schema) if data_arg is not None else None
    if given:
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise errors.CliError("validation", 8, "--data must be a JSON object to combine it with field flags")
        payload = {**payload, **given}
    if payload is None:
        if op.body_required:
            raise _missing_error(op, required_fields(op))
        return None
    if isinstance(payload, dict):
        missing = [name for name in required_fields(op) if name not in payload]
        if missing:
            raise _missing_error(op, missing)
    return payload
