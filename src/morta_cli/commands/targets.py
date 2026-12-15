"""What `morta export` and `morta import` read and write: a table or a view, found by its ID or a pasted link."""

import dataclasses
import urllib.parse
from typing import Literal

from morta_cli import errors, responses, urls
from morta_cli.commands import generated
from morta_cli.context import Ctx
from morta_cli.manifest import Operation

Action = Literal["read", "insert", "upsert", "describe"]

_ROUTES: dict[tuple[str, Action], tuple[str, str]] = {
    ("table", "read"): ("GET", "/v1/table/{table_id}/row"),
    ("view", "read"): ("GET", "/v1/table/views/{view_id}/rows"),
    ("table", "insert"): ("POST", "/v1/table/{table_id}/row"),
    ("view", "insert"): ("POST", "/v1/table/views/{view_id}/rows"),
    ("table", "upsert"): ("POST", "/v1/table/{table_id}/row/upsert"),
    ("view", "upsert"): ("POST", "/v1/table/views/{view_id}/rows/upsert"),
    ("table", "describe"): ("GET", "/v1/table/{table_id}"),
    ("view", "describe"): ("GET", "/v1/table/views/{view_id}"),
}
_RECORD_PARAMS = {"size": 1, "includeTotal": "false"}


@dataclasses.dataclass(frozen=True)
class Column:
    name: str
    kind: str | None = None


@dataclasses.dataclass(frozen=True)
class Target:
    kind: Literal["table", "view"]
    id: str

    def operation(self, action: Action) -> Operation:
        method, path = _ROUTES[(self.kind, action)]
        try:
            return generated.manifest().by_route(method, path)
        except KeyError as exc:
            raise errors.CliError(
                "unexpected",
                1,
                f"This version of the CLI doesn't know the API operation {method} {path}",
                hint="Upgrade morta-cli, or report this to support@morta.io",
            ) from exc

    def path(self, action: Action) -> str:
        return self.operation(action).path.replace(
            f"{{{self.kind}_id}}", urllib.parse.quote(self.id, safe="")
        )

    def columns(self, ctx: Ctx) -> list[Column] | None:
        """The columns in their order, or None when the API doesn't say.

        A table's own columns are shown to its Owners only, so for anyone else the names are read off one row; an
        empty table then tells nothing.
        """
        data, _ = responses.get_data(ctx.client(), self.path("describe"))
        listed = data.get("columns") if isinstance(data, dict) else None
        if isinstance(listed, list):
            return [
                Column(str(item["name"]), item.get("kind"))
                for item in listed
                if isinstance(item, dict)
            ]
        rows, _ = responses.get_data(ctx.client(), self.path("read"), _RECORD_PARAMS)
        if isinstance(rows, list) and rows and isinstance(rows[0].get("rowData"), dict):
            return [Column(name) for name in rows[0]["rowData"]]
        return None

    def row_total(self, ctx: Ctx) -> int:
        """How many rows the table (or view) shows now."""
        params = {"size": 1, "includeTotal": "true"}
        _, meta = responses.get_data(ctx.client(), self.path("read"), params)
        return int(meta.get("total") or 0)


def resolve(argument: str, *, as_view: bool) -> Target:
    """The table or view an ID or link names: a link with a view is that view, a link with only a table is the
    table, and a bare ID is a table unless `as_view` says otherwise."""
    link = urls.parse(argument)
    if as_view or (link is not None and link.view_id):
        return Target("view", urls.resolve_id("view_id", argument))
    return Target("table", urls.resolve_id("table_id", argument))


def plain(name: str) -> str:
    return name.strip().casefold()


def match_columns(
    requested: list[str], columns: list[Column] | None, *, not_found: str
) -> list[str]:
    """The table's name for each requested column: an exact match first, then ignoring case and surrounding
    spaces. Names the table doesn't have (reported as `not_found`: the names), or two requests for one column, are a
    validation error (exit 8).
    With no list of columns to check against, the names are used as given."""
    if columns is None:
        return list(requested)
    names = [column.name for column in columns]
    found: list[str] = []
    unknown: list[str] = []
    for name in requested:
        if name in names:
            found.append(name)
            continue
        loose = [candidate for candidate in names if plain(candidate) == plain(name)]
        if len(loose) == 1:
            found.append(loose[0])
        else:
            unknown.append(name or "(blank)")
    if unknown:
        raise errors.CliError(
            "validation",
            8,
            f"{not_found}: {', '.join(unknown)}",
            hint=f"Columns here: {', '.join(names)}",
        )
    repeated = sorted({name for name in found if found.count(name) > 1})
    if repeated:
        raise errors.CliError(
            "validation", 8, f"These columns are named twice: {', '.join(repeated)}"
        )
    return found


def count_rows(count: int) -> str:
    """"1 row", "1,204 rows"."""
    return f"{count:,} row" + ("" if count == 1 else "s")
