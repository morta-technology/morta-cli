import contextlib
import csv
import dataclasses
import itertools
import json
import os
import pathlib
import secrets
import sys
from collections.abc import Iterator
from typing import Any, Protocol, TextIO

import click

from morta_cli import catalogue, context, errors, output, paging, progress
from morta_cli.commands import options, targets
from morta_cli.context import Ctx

FORMATS = ("csv", "json")
PAGE_SIZE = 1000


class _Writer(Protocol):
    def start(self, columns: list[str]) -> None: ...

    def write(self, columns: list[str], row: dict[str, Any]) -> None: ...

    def finish(self) -> None: ...


class _CsvWriter:
    def __init__(self, out: TextIO) -> None:
        self._writer = csv.writer(out, lineterminator="\n")

    def start(self, columns: list[str]) -> None:
        self._writer.writerow(columns)

    def write(self, columns: list[str], row: dict[str, Any]) -> None:
        self._writer.writerow([output.csv_cell(row.get(column)) for column in columns])

    def finish(self) -> None:
        return None


class _JsonWriter:
    """One JSON array, written a row at a time: what has been written is a valid array once `finish` closes it."""

    def __init__(self, out: TextIO) -> None:
        self._out = out
        self._rows = 0

    def start(self, columns: list[str]) -> None:
        self._out.write("[")

    def write(self, columns: list[str], row: dict[str, Any]) -> None:
        text = json.dumps({column: row.get(column) for column in columns}, ensure_ascii=False, default=str)
        self._out.write(("," if self._rows else "") + "\n" + text)
        self._rows += 1

    def finish(self) -> None:
        self._out.write("\n]\n" if self._rows else "]\n")


@contextlib.contextmanager
def _destination(path: pathlib.Path | None) -> Iterator[TextIO]:
    """Stdout, or `path` written through a temporary file beside it that is renamed into place only once the
    export is complete, so a failed or interrupted export leaves no half-written file under the real name."""
    if path is None:
        yield sys.stdout
        return
    partial, descriptor = _new_partial_file(path)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            yield handle
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _new_partial_file(path: pathlib.Path) -> tuple[pathlib.Path, int]:
    """A temporary file beside `path` that didn't exist before: made exclusively under a random name, so a file or
    link already there is never written into. Unlike `mkstemp`'s, its permissions follow the umask, as the
    exported file's would."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    while True:
        partial = path.with_name(f".{path.name}.{secrets.token_hex(6)}.part")
        try:
            return partial, os.open(partial, flags, 0o666)
        except FileExistsError:
            continue


def _read_rows(ctx: Ctx, target: targets.Target, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every row's cells by column name, page after page by the API's page token. The API reads the token (and
    every other query key) in camelCase, as `nextPageToken`; a view's read takes one too, though the manifest
    lists page-number paging for it."""
    op = dataclasses.replace(target.operation("read"), paging="nextPageToken")
    try:
        for item in paging.iterate(
            ctx.client(), op, target.path("read"), params, limit=None, page_token=None
        ):
            yield item.get("rowData") or {}
    except paging.RepeatedToken as exc:
        raise errors.CliError(
            "unexpected", 1, "The server repeated a page token, so the export could never finish"
        ) from exc
    except paging.Unpaged as exc:
        raise errors.CliError("unexpected", 1, "The server didn't send a list of rows") from exc


def _summary_line(count: int, path: pathlib.Path | None) -> str:
    text = f"Exported {targets.count_rows(count)}"
    return f"{text} to {path}" if path else text


@click.command(
    name="export",
    help="Write every row of a table or view to a CSV or JSON file, or to the terminal.\n\n"
    "TABLE_OR_VIEW is an ID or a link. A link to a view exports that view, so its columns and filters apply.",
)
@options.global_options
@click.argument("target", metavar="TABLE_OR_VIEW")
@click.option(
    "--format", "fmt", type=click.Choice(FORMATS), default="csv", show_default=True, help="File format."
)
@click.option(
    "--out",
    type=click.Path(dir_okay=False, path_type=pathlib.Path),
    help="Write here instead of the terminal.",
)
@click.option("--columns", help="Comma-separated column names to export, in that order (default: all).")
@click.option("--view", "as_view", is_flag=True, help="Treat a bare ID as a view's rather than a table's.")
def export_cmd(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    target = targets.resolve(kwargs["target"], as_view=kwargs["as_view"])
    out: pathlib.Path | None = kwargs["out"]
    wanted = context.split_names(kwargs["columns"])
    params: dict[str, Any] = {"size": PAGE_SIZE, "includeTotal": "false"}
    if ctx.dry_run:
        output.render(ctx, ctx.describe_request("GET", target.path("read"), params, None))
        return
    known = target.columns(ctx)
    if wanted:
        chosen: list[str] | None = targets.match_columns(
            wanted, known, not_found="These columns aren't in the table"
        )
        if target.kind == "table":
            params["columns"] = chosen  # a view's read has no such filter: the rest are dropped on the way out
    else:
        chosen = [column.name for column in known] if known else None
    count = 0
    try:
        with progress.counting(ctx, "Exporting", None) as advance, _destination(out) as handle:
            writer: _Writer = _JsonWriter(handle) if kwargs["fmt"] == "json" else _CsvWriter(handle)
            rows = _read_rows(ctx, target, params)
            first = next(rows, None)
            columns = chosen if chosen is not None else list(first or {})
            writer.start(columns)
            for row in itertools.chain([] if first is None else [first], rows):
                writer.write(columns, row)
                count += 1
                advance(1)
            writer.finish()
    except BrokenPipeError:
        raise
    except OSError as exc:
        raise errors.CliError("usage", 2, f"Couldn't write {out or 'to standard output'}: {exc}") from exc
    except KeyboardInterrupt:
        after = "nothing was saved" if out else "the output is cut short"
        output.note(ctx, f"Stopped after {targets.count_rows(count)}; {after}.")
        raise
    if ctx.agent:
        if out:
            output.render(ctx, {"rows": count, "path": str(out), "format": kwargs["fmt"]})
        return
    output.done(ctx, _summary_line(count, out))


catalogue.register(
    "export",
    export_cmd,
    example="morta export <table_or_view> --format csv --out rows.csv",
    arguments={"table_or_view": "A table or view ID, or a link to one."},
)
