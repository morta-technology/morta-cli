import csv
import json
import os
import sys
from typing import Any, NoReturn, TextIO

import yaml
from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from morta_cli import errors, mascot
from morta_cli.context import Ctx

DISPLAY_COLUMNS: dict[str, list[str]] = {
    "hub": ["name", "publicId", "role"],
    "document": ["name", "publicId", "status"],
    "table": ["name", "publicId"],
    "user": ["name", "email", "publicId"],
}
_NAME_KEYS = ("name", "title")
_ID_KEYS = ("publicId", "id")
_EXTRA_SCALAR_COLUMNS = 3
_PIPED_TABLE_WIDTH = 10_000  # a piped table is never truncated to 80 columns


def dump_json(data: Any) -> str:
    """`data` as compact JSON on one line, as agents are sent it."""
    return json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))


def unwrap(body: Any) -> tuple[Any, dict[str, Any]]:
    """Split an API `{"data", "metadata"}` envelope; anything else is all data."""
    if isinstance(body, dict) and "data" in body and set(body) <= {"data", "metadata"}:
        return body["data"], body.get("metadata") or {}
    return body, {}


def _lookup(item: Any, path: str) -> Any:
    if isinstance(item, dict) and path in item:
        return item[path]
    current = item
    for part in path.split("."):
        if not (isinstance(current, dict) and part in current):
            return None
        current = current[part]
    return current


def _select(data: Any, fields: list[str] | None) -> Any:
    if not fields:
        return data

    def pick(item: Any) -> Any:
        return {name: _lookup(item, name) for name in fields} if isinstance(item, dict) else item

    return [pick(item) for item in data] if isinstance(data, list) else pick(data)


def _as_rows(data: Any) -> list[dict[str, Any]]:
    if data is None:
        return []
    items = data if isinstance(data, list) else [data]
    return [item if isinstance(item, dict) else {"value": item} for item in items]


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return dump_json(value)


# What a spreadsheet reads as the start of a formula: a cell of text starting with one would run as one when the
# file is opened, so a CSV writes it after a `'`, which shows it as text (`morta import` takes the `'` off again).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _formula_like(text: str) -> bool:
    """Whether the text, after any `'`s it starts with, starts like a formula: then one more `'` is the escape,
    so a value that itself starts `'=` is written `''=` and reads back as it was."""
    return text.lstrip("'").startswith(FORMULA_STARTS)


def csv_cell(value: Any) -> str:
    """The value as a CSV cell: as `cell` gives it, with text that a spreadsheet would run as a formula escaped."""
    text = cell(value)
    return "'" + text if isinstance(value, str) and _formula_like(text) else text


def from_csv_cell(text: str) -> str:
    """A CSV cell's text with `csv_cell`'s escape taken off."""
    return text[1:] if text.startswith("'") and _formula_like(text) else text


def _is_scalar(value: Any) -> bool:
    return not isinstance(value, (dict, list))


def _first_present(keys: tuple[str, ...], row: dict[str, Any]) -> str | None:
    return next((key for key in keys if key in row), None)


def _fallback_columns(row: dict[str, Any]) -> list[str]:
    firsts = (_first_present(keys, row) for keys in (_NAME_KEYS, _ID_KEYS))
    columns = [key for key in firsts if key]
    extras = [k for k, v in row.items() if k not in columns and _is_scalar(v)]
    return columns + extras[:_EXTRA_SCALAR_COLUMNS]


def _table_columns(rows: list[dict[str, Any]], resource: str | None) -> list[str]:
    wanted = DISPLAY_COLUMNS.get(resource or "", [])
    present = [c for c in wanted if any(c in row for row in rows)]
    return present or _fallback_columns(rows[0])


class _Console(Console):
    def on_broken_pipe(self) -> NoReturn:
        """Rich exits 1 here by default; let the root command's quiet exit 0 handle it like any write."""
        raise BrokenPipeError


def _console(stream: TextIO, *, agent: bool) -> Console:
    no_colour = agent or bool(os.environ.get("NO_COLOR"))
    return _Console(
        file=stream,
        color_system=None if no_colour else "auto",
        width=None if stream.isatty() else _PIPED_TABLE_WIDTH,
        highlight=False,
        markup=False,
    )


def stdout_console(ctx: Ctx) -> Console:
    """A Rich console on stdout, for a command that lays out its own table."""
    return _console(sys.stdout, agent=ctx.agent)


def _print_table(ctx: Ctx, data: Any, resource: str | None) -> None:
    console = stdout_console(ctx)
    if isinstance(data, dict):
        keys = ctx.fields or list(data)
        table = Table(box=box.SIMPLE, show_header=False, show_edge=False, pad_edge=False)
        table.add_column(style="bold")
        table.add_column()
        for key in keys:
            table.add_row(Text(key), Text(cell(data.get(key))))
        console.print(table)
        return
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        for row in _as_rows(data):
            console.print(Text(cell(row["value"])))
        return
    if not data:
        note(ctx, "No results")
        return
    columns = ctx.fields or _table_columns(data, resource)
    table = Table(box=box.SIMPLE_HEAD, show_edge=False, pad_edge=False, header_style="bold")
    for column in columns:
        table.add_column(column)
    for row in data:
        table.add_row(*(Text(cell(row.get(column))) for column in columns))
    console.print(table)


def _write_csv(ctx: Ctx, data: Any) -> None:
    rows = _as_rows(data)
    columns = ctx.fields or list(dict.fromkeys(key for row in rows for key in row))
    writer = csv.writer(sys.stdout, lineterminator="\n")
    if columns:
        writer.writerow(columns)
    for row in rows:
        writer.writerow([csv_cell(row.get(column)) for column in columns])


def _write_json(data: Any) -> None:
    if sys.stdout.isatty():
        text = json.dumps(data, ensure_ascii=False, default=str, indent=2)
    else:
        text = dump_json(data)
    sys.stdout.write(text + "\n")


def render(ctx: Ctx, data: Any, *, resource: str | None = None) -> None:
    """Print API data to stdout in the chosen output mode; `data` is already unwrapped. A dry run prints the request
    it would send, which --fields (naming fields of the response) doesn't apply to."""
    if not ctx.dry_run:
        data = _select(data, ctx.fields)
    if ctx.output == "json":
        _write_json(data)
    elif ctx.output == "csv":
        _write_csv(ctx, data)
    elif ctx.output == "yaml":
        sys.stdout.write(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False))
    else:
        _print_table(ctx, data, resource)


def error_payload(err: errors.CliError) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": err.code, "status": err.status, "message": err.message, "hint": err.hint}
    if err.field_errors:
        payload["errors"] = err.field_errors
    return {"error": payload}


def _field_error_line(item: Any) -> str:
    """One of the API's per-field errors as a line: `name: what was wrong`."""
    if not isinstance(item, dict):
        return f"  {item}"
    messages = item.get("messages")
    said = "; ".join(map(str, messages)) if isinstance(messages, list) else dump_json(messages)
    return f"  {item.get('attribute', '?')}: {said}"


def emit_error(agent: bool, err: errors.CliError, *, show_mort: bool = False) -> None:
    """Write an error to stderr: one JSON object in agent mode, otherwise a short message, with Mort's error face
    in front of it when he may show and stderr is a terminal."""
    if agent:
        sys.stderr.write(dump_json(error_payload(err)) + "\n")
        return
    console = _console(sys.stderr, agent=False)
    lines = [Text.assemble(("Error: ", "bold red"), err.message)]
    lines += [Text(_field_error_line(item)) for item in err.field_errors or []]
    if err.hint:
        lines.append(Text(err.hint, style="dim"))
    if show_mort and sys.stderr.isatty():
        console.print(mascot.beside("error", lines, console, small=True))
        return
    for line in lines:
        console.print(line)


def note(ctx: Ctx, text: str) -> None:
    """A progress or status line on stderr; silent with --quiet."""
    emit_note(ctx.agent, ctx.quiet, text)


def done(ctx: Ctx, message: str) -> None:
    """The line that ends a command that did a job: Mort pleased on a terminal, else a plain status line on stderr.
    Agents get none: a command that has a result for them prints it as JSON instead."""
    if ctx.agent:
        return
    if mascot.shows_on(ctx, sys.stderr):
        mascot.celebrate(ctx, message)
    else:
        note(ctx, message)


def emit_note(agent: bool, quiet: bool, text: str) -> None:
    if quiet:
        return
    sys.stderr.write(json.dumps({"note": text}, ensure_ascii=False) + "\n" if agent else text + "\n")
