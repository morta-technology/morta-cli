import dataclasses
import json
import pathlib
import sys
from collections.abc import Iterator
from typing import Any

import click

from morta_cli import catalogue, csv_source, errors, output, progress
from morta_cli.commands import options, targets
from morta_cli.context import Ctx

MAX_BATCH_SIZE = 2500  # what one insert or upsert request accepts
DEFAULT_BATCH_SIZE = 500
_MAX_ERRORS = 200
_SHOWN_ERRORS = 10
_LIST_KINDS = frozenset({"multiselect", "multilink", "attachment"})
_REPEATS_BEFORE_GIVING_UP = 3


class _BadRow(Exception):
    """A row that can't be sent; its message says why."""


@dataclasses.dataclass
class _Plan:
    """How a row of the file becomes the cells of a row of the table."""

    names: list[str]
    kinds: dict[str, str | None]
    upsert_on: str | None


@dataclasses.dataclass
class _Batch:
    rows: list[dict[str, Any]]
    first_line: int
    last_line: int
    consumed: int  # rows of the file read to make it, those left out as bad included

    def lines(self) -> str:
        return str(self.first_line) if self.first_line == self.last_line else f"{self.first_line}-{self.last_line}"


@dataclasses.dataclass
class _Tally:
    created: int = 0
    updated: int = 0
    failed: int = 0
    unsplit: int = 0  # rows written to a table whose growth couldn't be read, so not known to be new or not
    skipped: int = 0  # rows left unsent when the import gave up
    errors: list[dict[str, str]] = dataclasses.field(default_factory=list)
    in_flight: bool = False  # a request is out, and may or may not have landed
    repeats: int = 0  # batches in a row rejected with `last_rejection`
    last_rejection: str | None = None
    gave_up: str | None = None

    @property
    def written(self) -> int:
        return self.created + self.updated + self.unsplit

    def fail(self, lines: str, message: str, rows: int = 1) -> None:
        self.failed += rows
        if len(self.errors) < _MAX_ERRORS:
            self.errors.append({"lines": lines, "message": message})

    def reject(self, batch: "_Batch", message: str) -> None:
        self.fail(batch.lines(), message, len(batch.rows))
        self.repeats = self.repeats + 1 if message == self.last_rejection else 1
        self.last_rejection = message
        if self.repeats >= _REPEATS_BEFORE_GIVING_UP:
            self.gave_up = message

    def accept(self) -> None:
        self.repeats, self.last_rejection = 0, None

    def as_dict(self) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "created": self.created,
            "updated": self.updated,
            "failed": self.failed,
            "errors": self.errors,
        }
        if self.unsplit:
            summary["unsplit"] = self.unsplit
        if self.skipped:
            summary["skipped"] = self.skipped
        return summary

    def progress(self) -> dict[str, Any]:
        """The tally with how many rows are written, and whether that count is a floor (a request was still out)."""
        return {**self.as_dict(), "written": self.written, "atLeast": self.in_flight}

    def split_line(self) -> str:
        unsplit = f", {self.unsplit:,} not counted as either" if self.unsplit else ""
        return f"{self.created:,} created, {self.updated:,} updated{unsplit}"

    def line(self) -> str:
        unsplit = f", {self.unsplit:,} not counted as new or updated" if self.unsplit else ""
        return f"Created {self.created:,}, updated {self.updated:,}, failed {self.failed:,}{unsplit}"


def _value(cell: str, kind: str | None) -> Any:
    """The cell as the API wants it: text, except a list a list-valued column was exported as. Where the column's
    kind isn't known (only a table's Owners are shown its columns) a list of strings is taken to be one. Text an
    export escaped so a spreadsheet wouldn't run it as a formula (`'=SUM(A1)`) is sent as it was (`=SUM(A1)`)."""
    cell = output.from_csv_cell(cell)
    if cell.lstrip().startswith("[") and (kind in _LIST_KINDS or kind is None):
        try:
            parsed = json.loads(cell)
        except ValueError:
            return cell
        if isinstance(parsed, list) and (kind is not None or all(isinstance(item, str) for item in parsed)):
            return parsed
    return cell


def _row_data(cells: list[str], plan: _Plan) -> dict[str, Any]:
    """The row's cells by column name. An empty cell is left out, not sent: on an upsert that leaves the existing
    value as it is, and on an insert the column gets its default, where an empty string would be rejected by
    number and date columns."""
    width = len(plan.names)
    if any(cell.strip() for cell in cells[width:]):
        raise _BadRow(f"Has more values than the header has columns ({width}).")
    data = {name: _value(cell, plan.kinds.get(name)) for name, cell in zip(plan.names, cells) if cell.strip()}
    if plan.upsert_on and plan.upsert_on not in data:
        raise _BadRow(f"No value in {plan.upsert_on}, the column rows are matched on.")
    return data


def _batches(source: csv_source.CsvFile, plan: _Plan, size: int, tally: _Tally) -> Iterator[_Batch]:
    """The file's rows in requests of `size`; rows that can't be sent are counted in `tally` as they are met."""
    rows: list[dict[str, Any]] = []
    consumed = first = last = 0
    for line, cells in source.rows():
        consumed += 1
        try:
            rows.append(_row_data(cells, plan))
        except _BadRow as bad:
            tally.fail(str(line), str(bad))
            last = line
            continue
        first = first or line
        last = line
        if len(rows) == size:
            yield _Batch(rows, first, last, consumed)
            rows, consumed, first = [], 0, 0
    if consumed:
        yield _Batch(rows, first or last, last, consumed)


def _make_plan(names: list[str], columns: list[targets.Column] | None, upsert_on: str | None, not_found: str) -> _Plan:
    """The plan for rows that use the column `names`; `upsert_on`, when given, must be one of them."""
    key = None
    if upsert_on:
        key = targets.match_columns([upsert_on], [targets.Column(name) for name in names], not_found=not_found)[0]
    return _Plan(names, {column.name: column.kind for column in columns or []}, key)


def _plan(ctx: Ctx, target: targets.Target, source: csv_source.CsvFile, upsert_on: str | None) -> _Plan:
    blank = [str(number) for number, header in enumerate(source.headers, 1) if not header.strip()]
    if blank:
        raise errors.CliError(
            "validation", 8, f"The header row has no name for column {', '.join(blank)}", hint="Name every column"
        )
    columns = target.columns(ctx)
    if columns is None:
        output.note(ctx, "Couldn't read this table's column names, so the file's headers are sent as they are.")
    names = targets.match_columns(source.headers, columns, not_found="These columns in the file aren't in the table")
    return _make_plan(names, columns, upsert_on, "--upsert-on must be one of the file's columns; not found")


def _body(plan: _Plan, rows: list[dict[str, Any]]) -> dict[str, Any]:
    body: dict[str, Any] = {"rows": [{"rowData": row} for row in rows]}
    if plan.upsert_on:
        body["upsertColumnName"] = plan.upsert_on
    return body


def _dry_run(
    ctx: Ctx, target: targets.Target, action: targets.Action, plan: _Plan, batches: Iterator[_Batch], tally: _Tally
) -> None:
    sent = [batch for batch in batches if batch.rows]
    first = _body(plan, sent[0].rows) if sent else None
    request = ctx.describe_request("POST", target.path(action), None, first) if first else None
    output.render(
        ctx,
        {
            "rows": sum(len(batch.rows) for batch in sent),
            "batches": len(sent),
            "failed": tally.failed,
            "errors": tally.errors,
            "request": request,
        },
    )


def _stopped(ctx: Ctx, tally: _Tally, *, interrupted: bool) -> None:
    """Say how far an import got when it didn't finish, to stderr whatever --quiet says: it is what tells the
    person what is already in the table. A request still out when Ctrl-C came may have landed, so then the count is
    a floor."""
    at_least = "at least " if tally.in_flight else ""
    message = f"Stopped after {at_least}{tally.written:,} rows were written ({tally.split_line()})."
    if ctx.agent:
        payload = {"interrupted": interrupted, **tally.progress(), "message": message}
        sys.stderr.write(output.dump_json(payload) + "\n")
    else:
        sys.stderr.write(message + "\n")


def _send(
    ctx: Ctx,
    target: targets.Target,
    action: targets.Action,
    plan: _Plan,
    batch: _Batch,
    tally: _Tally,
    total: int | None,
) -> int | None:
    """Send one batch and count it. For an upsert, `total` is the row count before it (None when unknown) and
    the row count after is returned."""
    tally.in_flight = True
    try:
        ctx.client().request("POST", target.path(action), json=_body(plan, batch.rows))
    except errors.CliError as err:
        tally.in_flight = False
        if err.exit_code != 8:
            raise
        tally.reject(batch, err.message)
        return total
    tally.in_flight = False
    tally.accept()
    if not plan.upsert_on:
        tally.created += len(batch.rows)
        return None
    # An upsert's answer doesn't say which rows it added, so they are the growth of the row count. The batch is
    # written either way: it is counted first, and split only once the count has been read.
    tally.unsplit += len(batch.rows)
    try:
        now = target.row_total(ctx)
    except errors.CliError:
        return None
    if total is not None:
        added = min(max(now - total, 0), len(batch.rows))
        tally.unsplit -= len(batch.rows)
        tally.created += added
        tally.updated += len(batch.rows) - added
    return now


def _run(
    ctx: Ctx,
    target: targets.Target,
    action: targets.Action,
    plan: _Plan,
    batches: Iterator[_Batch],
    tally: _Tally,
    to_read: int | None,
) -> None:
    total = target.row_total(ctx) if plan.upsert_on else None
    try:
        with progress.counting(ctx, "Importing", to_read) as advance:
            for batch in batches:
                if batch.rows:
                    total = _send(ctx, target, action, plan, batch, tally, total)
                advance(batch.consumed)
                if tally.gave_up:
                    tally.skipped = sum(len(rest.rows) for rest in batches)
                    break
    except KeyboardInterrupt:
        _stopped(ctx, tally, interrupted=True)
        raise
    except errors.CliError:
        if tally.written:
            _stopped(ctx, tally, interrupted=False)
        raise


class PartialImport(errors.CliError):
    """An import that failed after some batches were written: `progress` says how far it got."""

    def __init__(self, err: errors.CliError, progress: dict[str, Any]) -> None:
        super().__init__(
            err.code, err.exit_code, err.message, status=err.status, hint=err.hint, field_errors=err.field_errors
        )
        self.progress = progress


def _column_names(rows: list[dict[str, Any]], columns: list[targets.Column] | None) -> dict[str, str]:
    """The table's name for each column name the rows use; names that differ only in case or spaces are one column."""
    seen: dict[str, str] = {}
    for name in dict.fromkeys(name for row in rows for name in row):
        seen.setdefault(targets.plain(name), name)
    matched = dict(
        zip(seen, targets.match_columns(list(seen.values()), columns, not_found="These columns aren't in the table"))
    )
    return {name: matched[targets.plain(name)] for row in rows for name in row}


def write_rows(
    ctx: Ctx,
    target: targets.Target,
    rows: list[dict[str, Any]],
    upsert_on: str | None,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> dict[str, Any]:
    """Add rows given as column name to value, or update the ones whose `upsert_on` column matches, as `import`
    does for a file; returns the tally (created, updated, failed, errors). Column names match ignoring case and
    surrounding spaces. If a request fails once rows were written, raises PartialImport."""
    columns = target.columns(ctx)
    renamed = _column_names(rows, columns)
    used = list(dict.fromkeys(renamed.values()))
    plan = _make_plan(used, columns, upsert_on, "upsert_on must be one of the columns in the rows; not found")
    key = plan.upsert_on
    tally = _Tally()
    batches: list[_Batch] = []
    for start in range(0, len(rows), batch_size):
        good: list[dict[str, Any]] = []
        for number, row in enumerate(rows[start : start + batch_size], start + 1):
            named = {renamed[name]: value for name, value in row.items()}
            if len(named) < len(row):
                tally.fail(str(number), "Names one column twice.")
            elif key and named.get(key) in (None, ""):
                tally.fail(str(number), f"No value in {key}, the column rows are matched on.")
            else:
                good.append(named)
        last = min(start + batch_size, len(rows))
        batches.append(_Batch(good, start + 1, last, last - start))
    try:
        _run(ctx, target, "upsert" if key else "insert", plan, iter(batches), tally, None)
    except errors.CliError as err:
        if not tally.written:
            raise
        raise PartialImport(err, tally.progress()) from err
    return tally.as_dict()


def _report(ctx: Ctx, tally: _Tally) -> None:
    if ctx.agent:
        output.render(ctx, tally.as_dict())
    elif tally.failed:
        output.note(ctx, tally.line())
    else:
        output.done(ctx, tally.line())
    if not tally.failed:
        return
    if not ctx.agent:
        for problem in tally.errors[:_SHOWN_ERRORS]:
            output.note(ctx, f"  Lines {problem['lines']}: {problem['message']}")
        if len(tally.errors) > _SHOWN_ERRORS:
            output.note(ctx, f"  and {len(tally.errors) - _SHOWN_ERRORS} more")
    if tally.gave_up:
        raise errors.CliError(
            "validation",
            8,
            f"Gave up after {_REPEATS_BEFORE_GIVING_UP} batches in a row were rejected with the same message: "
            f"{tally.gave_up} {targets.count_rows(tally.skipped)} were not sent, "
            f"and {targets.count_rows(tally.failed)} could not be imported.",
        )
    raise errors.CliError("validation", 8, f"{targets.count_rows(tally.failed)} could not be imported")


def _count(source: csv_source.CsvFile) -> int:
    return sum(1 for _ in source.rows())


@click.command(
    name="import",
    help="Add the rows of a CSV file to a table, or update them in place with --upsert-on.\n\n"
    "The file's first row names the columns; each must match a column of the table (ignoring case). "
    "Empty cells are left out: an inserted row gets the column's default, an upserted one keeps its value.",
)
@options.global_options
@click.argument("target", metavar="TABLE")
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=pathlib.Path))
@click.option(
    "--upsert-on",
    metavar="COLUMN",
    help="Update the row whose COLUMN has the same value, and add the rest. COLUMN must be one of the file's.",
)
@click.option(
    "--batch-size",
    type=click.IntRange(1, MAX_BATCH_SIZE),
    default=DEFAULT_BATCH_SIZE,
    show_default=True,
    help="Rows to send in each request.",
)
@click.option("--view", "as_view", is_flag=True, help="Treat a bare ID as a view's rather than a table's.")
def import_cmd(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    target = targets.resolve(kwargs["target"], as_view=kwargs["as_view"])
    source = csv_source.open_csv(kwargs["file"])
    plan = _plan(ctx, target, source, kwargs["upsert_on"])
    action: targets.Action = "upsert" if plan.upsert_on else "insert"
    tally = _Tally()
    batches = _batches(source, plan, kwargs["batch_size"], tally)
    if ctx.dry_run:
        _dry_run(ctx, target, action, plan, batches, tally)
        if tally.failed:
            raise errors.CliError("validation", 8, f"{targets.count_rows(tally.failed)} could not be imported")
        return
    _run(ctx, target, action, plan, batches, tally, _count(source) if progress.enabled(ctx) else None)
    _report(ctx, tally)


catalogue.register(
    "import",
    import_cmd,
    example="morta import <table> <file> --upsert-on <column>",
    arguments={"table": "A table ID or a link to one (a view's, with --view).", "file": "The CSV file to read."},
)
