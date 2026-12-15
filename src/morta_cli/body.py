import json
import pathlib
import sys
from typing import Any

from morta_cli import errors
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
    payload = _parse(data_arg) if data_arg is not None else None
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
