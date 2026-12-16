"""The MCP server behind `morta mcp`: a few curated tools, and the catalogue for everything else.

The tools call the same functions the commands do. stdout belongs to the protocol, so nothing here prints: results
go back as tool results, and a failure is the agent-mode `{"error": {...}}` object with `isError` set.
"""

import dataclasses
import functools
import inspect
import urllib.parse
from collections.abc import Callable
from typing import Any

import httpx
from mcp import types as mcp_types
from mcp.server.mcpserver import MCPServer

from morta_cli import __version__, catalogue, errors, mcp_request, output, paging, responses, sensitive, urls
from morta_cli.commands import auth, catalogue_cmd, generated, import_cmd, open_cmd, targets
from morta_cli.context import Ctx
from morta_cli.manifest import Manifest, Operation

DEFAULT_ROWS = mcp_request.DEFAULT_ROWS
MAX_ROWS = mcp_request.MAX_ROWS
MAX_RESULT_BYTES = 100_000
_SIGN_IN_HINT = 'Ask the user to run "morta login" in a terminal (or set MORTA_API_KEY for the server), then try again'
_MAX_LISTED = 40
_REPORT_HINT = "Please report this to support@morta.io"
_INSTRUCTIONS = (
    "Morta: Hubs hold Documents and tables. Use the curated tools for common jobs; for anything else, "
    "find_command, then describe_command, then run_command."
)
_MORE_ROWS = (
    "More rows exist. Call get_rows again with the same filter and page_token set to nextPageToken "
    f"(limit up to {MAX_ROWS}). For a whole table ask the user to run `morta export` in a terminal."
)
_CUT_ROWS = "The result was cut to fit; ask for a smaller limit or narrow it with a filter."
_CUT_DATA = (
    "The response was cut to fit. For a table's rows use get_rows with a filter, or ask the user to run "
    "`morta export` (or the command itself) in a terminal."
)
_MORE_PAGES = (
    "More rows exist. Call run_command again with options.page_token set to nextPageToken "
    f"(options.limit up to {MAX_ROWS})."
)
_ROW_LIMIT_NOTE = f"More rows exist than limit; raise limit (up to {MAX_ROWS}), or narrow the request."

# Hand-written commands have no generated operation: these have a curated tool, the rest need a terminal.
_CURATED_TOOL = {
    "morta whoami": "whoami",
    "morta open": "open_url",
    "morta export": "get_rows",
    "morta import": "add_or_update_rows",
    "morta commands": "find_command",
    "morta describe": "describe_command",
}
_READ_ONLY = mcp_types.ToolAnnotations(read_only_hint=True, open_world_hint=True)
_WRITES = mcp_types.ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True)


def _ok(data: Any, *, is_error: bool = False, notes: list[str] | None = None) -> mcp_types.CallToolResult:
    if notes and isinstance(data, dict):
        data = {**data, "note": " ".join(filter(None, [data.get("note"), *notes]))}
    text = mcp_types.TextContent(type="text", text=output.dump_json(data))
    return mcp_types.CallToolResult(content=[text], is_error=is_error)


def _fail(err: errors.CliError, extra: dict[str, Any] | None = None) -> mcp_types.CallToolResult:
    """The error object as agent mode prints it, with `extra` beside it."""
    if err.exit_code == 5:
        err = errors.CliError(
            err.code, err.exit_code, err.message, status=err.status, hint=_SIGN_IN_HINT, field_errors=err.field_errors
        )
    return _ok({**output.error_payload(err), **(extra or {})}, is_error=True)


def _response(
    resp: httpx.Response, notes: list[str] | None = None, *, cut: int | None = None
) -> mcp_types.CallToolResult:
    """A response that isn't a page of rows, as it came (a list cut to `cut` items, and all of it cut to fit)."""
    return _ok(_fit(mcp_request.cut_list(mcp_request.response_data(resp), cut), "data", _CUT_DATA), notes=notes)


def _guarded(tool: Callable[..., mcp_types.CallToolResult]) -> Callable[..., mcp_types.CallToolResult]:
    """Turn whatever a tool raises into the structured error result, so nothing surfaces as a raw exception."""

    @functools.wraps(tool)
    def run(*args: Any, **kwargs: Any) -> mcp_types.CallToolResult:
        try:
            return tool(*args, **kwargs)
        except errors.CliError as err:
            return _fail(err)
        except Exception as exc:
            message = f"Unexpected error: {type(exc).__name__}: {exc}"
            return _fail(errors.CliError("unexpected", 1, message, hint=_REPORT_HINT))

    return run


def _size(data: Any) -> int:
    return len(output.dump_json(data).encode("utf-8"))


def _fit(payload: dict[str, Any], key: str, note: str) -> dict[str, Any]:
    """`payload`, with what is under `key` cut until its JSON is within MAX_RESULT_BYTES, and `note` saying so."""
    if _size(payload) <= MAX_RESULT_BYTES:
        return payload
    items = payload[key]
    cut = {k: v for k, v in payload.items() if k != "nextPageToken"}  # it can't continue from where this cuts
    cut.update(truncated=True, note=note)
    if not isinstance(items, list):
        preview = output.dump_json(items).encode("utf-8")[: MAX_RESULT_BYTES // 2]
        return {**cut, key: preview.decode("utf-8", errors="ignore") + "... [cut]"}
    low, high = 0, len(items)
    while low < high:
        middle = (low + high + 1) // 2
        if _size({**cut, key: items[:middle], "count": middle}) <= MAX_RESULT_BYTES:
            low = middle
        else:
            high = middle - 1
    return {**cut, key: items[:low], "count": low, "total": len(items)}


def _pick(items: Any, kind: str) -> list[dict[str, Any]]:
    """What a person needs of each hub, table or document to choose one: its name, ID and status or role."""
    if not isinstance(items, list):
        return []
    wanted = output.DISPLAY_COLUMNS[kind]
    return [{key: item[key] for key in wanted if key in item} for item in items if isinstance(item, dict)]


def _words(command: str) -> list[str]:
    return command.split()


def _condition(item: dict[str, Any]) -> dict[str, Any]:
    missing = [key for key in ("columnName", "filterType") if key not in item]
    if missing:
        raise errors.CliError(
            "validation",
            8,
            f"Each filter needs {' and '.join(missing)}",
            hint='For example {"columnName": "Status", "filterType": "eq", "value": "Open"}',
        )
    if "value" not in item and "multipleValues" not in item:
        return {**item, "value": None}  # the API wants one or the other, even for is_null
    return item


def _not_here(command: str) -> errors.CliError:
    tool = _CURATED_TOOL.get(command)
    if tool:
        return errors.CliError("usage", 2, f"{command} isn't run through run_command", hint=f"Use the {tool} tool")
    return errors.CliError(
        "usage", 2, f"{command} can only be run in a terminal", hint="Ask the user to run it themselves"
    )


def _group_error(group: dict[str, Any]) -> errors.CliError:
    held = [item["command"] for item in group.get("commands", [])]
    held += [f"{item['command']} (a group of {item['commands']})" for item in group.get("groups", [])]
    shown = ", ".join(held[:_MAX_LISTED])
    more = f" and {len(held) - _MAX_LISTED} more" if len(held) > _MAX_LISTED else ""
    return errors.CliError(
        "usage",
        2,
        f"{group['command']} is a command group, not a command. It holds: {shown}{more}",
        hint="Run one of those; describe_command shows what it takes",
    )


def _needs_confirmation(op: Operation) -> str | None:
    """Why an operation is refused until the user has agreed, if it is."""
    if op.destructive:
        return f"{op.summary.rstrip('.?') or 'this'} changes or removes data"
    if sensitive.mints_credential(op):
        return "this creates an API key, and its secret would come back to you"
    if sensitive.reveals_webhook_headers(op):
        return "this shows the Hub's webhooks with their custom headers, which can hold the receiver's credentials"
    if sensitive.reveals_secret(op):
        return "this shows a Hub's secrets, and their values would come back to you"
    return None


def _routing(manifest: Manifest, item: dict[str, Any]) -> dict[str, Any]:
    """`item`, told where to run it from when run_command can't."""
    command = item.get("command", "")
    if item.get("kind") == "group" or manifest.find(_words(command)[1:]) is not None:
        return item
    tool = _CURATED_TOOL.get(command)
    return {**item, "use_tool": tool} if tool else {**item, "terminal_only": True}


class _Tools:
    """The tools, bound to one signed-in context. Docstrings are what the model reads."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx

    def _manifest(self) -> Manifest:
        return generated.manifest()

    def _link_notes(self, *texts: Any) -> list[str]:
        """Warnings about links from another region's site (the CLI prints these to stderr, which a model can't see)."""
        found = (urls.parse(text) for text in texts if isinstance(text, str))
        notes = (urls.region_note(link, self.ctx.profile.region) for link in found if link)
        return list(dict.fromkeys(note for note in notes if note))

    @_guarded
    def whoami(self) -> mcp_types.CallToolResult:
        """Who the Morta key belongs to, and its region. Call first to check the user is signed in."""
        return _ok(auth.current_user(self.ctx))

    @_guarded
    def list_hubs(self) -> mcp_types.CallToolResult:
        """List the Hubs the user belongs to, with their IDs. Start here. For members, tags or settings of a Hub use find_command."""
        hubs, _ = responses.get_data(self.ctx.client(), "/v1/user/hubs")
        return _ok(_pick(hubs, "hub"))

    @_guarded
    def list_hub_resources(self, hub: str) -> mcp_types.CallToolResult:
        """List a Hub's tables and Documents with their IDs. `hub` is a Hub ID or a link to one. Read a table with get_rows."""
        hub_id = urllib.parse.quote(urls.resolve_id("hub_id", hub), safe="")  # one path segment, whatever it holds
        client = self.ctx.client()
        found = {}
        for kind in ("table", "document"):
            listed, _ = responses.get_data(client, f"/v1/hub/{hub_id}/{kind}s")
            found[f"{kind}s"] = _pick(listed, kind)
        return _ok(found, notes=self._link_notes(hub))

    @_guarded
    def get_rows(
        self,
        table_or_view: str,
        limit: int = DEFAULT_ROWS,
        filter: list[dict[str, Any]] | None = None,
        page_token: str | None = None,
        view: bool = False,
    ) -> mcp_types.CallToolResult:
        """Read rows of a table or view (ID or link; a link to a view reads that view; view=true for a bare view ID).

        limit defaults to 100, at most 1000; when more exist the result has truncated and nextPageToken to pass back
        as page_token. filter is a list of conditions that must all match, each {"columnName", "filterType",
        "value"} where filterType is eq, neq, gt, gte, lt, lte, contains, not_contains, starts_with, ends_with,
        is_null or is_not_null; one_of and not_one_of take "multipleValues": [...] instead of value.
        For sorting, column choice or anything else about a table use find_command and run_command.
        """
        target = targets.resolve(table_or_view, as_view=view)
        params: dict[str, Any] = {"size": max(1, min(limit, MAX_ROWS)), "includeTotal": "false"}
        if filter:
            params["filter"] = [output.dump_json(_condition(item)) for item in filter]
        if page_token:
            params["nextPageToken"] = page_token
        data, meta = responses.get_data(self.ctx.client(), target.path("read"), params)
        if not isinstance(data, list):
            raise errors.CliError("unexpected", 1, "The server didn't send a list of rows")
        rows = [{"publicId": row.get("publicId"), "rowData": row.get("rowData")} for row in data]
        payload: dict[str, Any] = {"rows": rows, "count": len(rows)}
        if token := meta.get("nextPageToken"):
            payload.update(truncated=True, nextPageToken=token, note=_MORE_ROWS)
        return _ok(_fit(payload, "rows", _CUT_ROWS), notes=self._link_notes(table_or_view))

    @_guarded
    def add_or_update_rows(
        self, table: str, rows: list[dict[str, Any]], upsert_on: str | None = None, view: bool = False
    ) -> mcp_types.CallToolResult:
        """Add rows to a table, or update them. `table` is an ID or link; each row maps column names to values.

        With upsert_on (a column name) a row whose value there already exists is updated and the rest are added;
        without it every row is added. Returns created, updated, failed and the errors for failed rows.
        To delete rows or change columns use find_command and run_command.
        """
        if not rows:
            raise errors.CliError("validation", 8, "rows is empty", hint="Give at least one row")
        target = targets.resolve(table, as_view=view)
        notes = self._link_notes(table)
        try:
            summary = import_cmd.write_rows(self.ctx, target, rows, upsert_on)
        except import_cmd.PartialImport as err:
            return _fail(_stopped(err), extra=err.progress)
        written = summary["created"] + summary["updated"] + summary.get("unsplit", 0)
        return _ok(summary, is_error=bool(summary["failed"] and not written), notes=notes)

    @_guarded
    def open_url(self, url: str) -> mcp_types.CallToolResult:
        """Say what a Morta link points at (a Hub, Document, table or view), with its name and IDs."""
        link, kind = open_cmd.parse_link(url)
        info, problem = open_cmd.link_info(self.ctx, link, kind)
        notes = [f"Couldn't fetch its name: {problem}"] if problem else []
        return _ok(info, notes=[*notes, *self._link_notes(url)])

    @_guarded
    def find_command(self, query: str) -> mcp_types.CallToolResult:
        """Search every Morta command by what you want to do, e.g. "delete a column". Then describe_command."""
        manifest = self._manifest()
        found = [_routing(manifest, catalogue.summarise(item)) for item in catalogue.search(manifest, query)]
        return _ok(found or {"commands": [], "note": "Nothing matches; try other words"})

    @_guarded
    def describe_command(self, command: str) -> mcp_types.CallToolResult:
        """Everything about one command: its arguments, options, request body schema and an example."""
        manifest = self._manifest()
        words = _words(command)
        item = catalogue.find(manifest, words) or catalogue.group(manifest, words)
        if item is None:
            raise catalogue_cmd.unknown_command(manifest, words)
        return _ok(_routing(manifest, item))

    @_guarded
    def run_command(
        self,
        command: str,
        arguments: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        confirm: bool = False,
    ) -> mcp_types.CallToolResult:
        """Run any Morta command found with find_command and described with describe_command.

        command is its words, e.g. "table column create". arguments name its path values, e.g. {"table_id": "..."}
        (a Morta link works for an ID); options and body are as describe_command shows them. A command that changes or deletes data is refused
        until the user has agreed: ask them, then repeat the call with confirm=true; so is one that creates an API
        key or shows a Hub's secrets or webhooks. Paged results stop at options.limit (100 by default, at most 1000); other
        lists come whole unless options.limit is given.
        """
        manifest = self._manifest()
        words = _words(command)
        words = words[1:] if words[:1] == [catalogue.ROOT] else words
        op = manifest.find(words)
        if op is None:
            if catalogue.find(manifest, words) is not None:
                raise _not_here(catalogue.command_name(words))
            if group := catalogue.group(manifest, words):
                raise _group_error(group)
            raise catalogue_cmd.unknown_command(manifest, words)
        if op.multipart:
            raise errors.CliError(
                "usage", 2, "This command uploads a file", hint="Ask the user to run it in a terminal"
            )
        request = mcp_request.prepare(op, arguments or {}, options or {}, body)
        if (why := _needs_confirmation(op)) and not confirm:
            raise errors.CliError(
                "usage",
                2,
                f"Refusing to run without confirmation: {why}",
                hint="Ask the user to confirm, then call again with confirm: true",
            )
        notes = self._link_notes(*(arguments or {}).values())
        client = self.ctx.client()
        if not op.paging:
            resp = client.request(op.method, request.path, params=request.query or None, json=request.payload)
            return _response(resp, notes, cut=request.cut)
        if (token_name := paging.token_param(op)) and any(p.name == "size" for p in op.params):
            return self._one_page(op, request, token_name, notes)
        rows: list[Any] = []
        truncated = False
        try:
            for row in paging.iterate(
                client, op, request.path, request.query, limit=request.limit, page_token=request.page_token
            ):
                rows.append(row)
        except paging.Truncated:
            truncated = True
        except paging.RepeatedToken as exc:
            raise errors.CliError("unexpected", 1, "The server repeated a page token") from exc
        except paging.Unpaged as unpaged:
            return _response(unpaged.response)
        payload: dict[str, Any] = {"data": rows, "count": len(rows)}
        if truncated:
            payload.update(truncated=True, note=_ROW_LIMIT_NOTE)
        return _ok(_fit(payload, "data", _CUT_ROWS), notes=notes)

    def _one_page(
        self, op: Operation, request: mcp_request.Request, token_name: str, notes: list[str]
    ) -> mcp_types.CallToolResult:
        """A token-paged read as one page of `limit` rows, so the token it ends with continues from there."""
        query = {**request.query, "size": min(int(request.query.get("size", request.limit)), request.limit)}
        if request.page_token:
            query[token_name] = request.page_token
        resp = self.ctx.client().request(op.method, request.path, params=query)
        data, meta = paging.split_page(resp)
        if data is None:
            return _response(resp, notes)
        payload: dict[str, Any] = {"data": data, "count": len(data)}
        if token := paging.next_token(meta):
            payload.update(truncated=True, nextPageToken=token, note=_MORE_PAGES)
        return _ok(_fit(payload, "data", _CUT_ROWS), notes=notes)


def _stopped(err: import_cmd.PartialImport) -> errors.CliError:
    progress = err.progress
    at_least = "at least " if progress["atLeast"] else ""
    message = (
        f"{err.message}. Stopped after {at_least}{progress['written']} rows were written "
        f"({progress['created']} created, {progress['updated']} updated). Don't resend those rows as plain inserts: "
        "they are already in the table."
    )
    hint = err.hint or "To send the rest safely, use upsert_on with a column that identifies each row"
    return errors.CliError(err.code, err.exit_code, message, status=err.status, hint=hint, field_errors=err.field_errors)


def quiet(ctx: Ctx) -> Ctx:
    """`ctx` as the server needs it: JSON, and no mascot, spinner, progress, notes or prompts, as stdout is the
    protocol's and a person isn't watching."""
    return dataclasses.replace(
        ctx, agent=True, quiet=True, mascot=False, output="json", fields=None, dry_run=False, yes=False
    )


def build_server(ctx: Ctx) -> MCPServer:
    """The server for `ctx`. Nothing is read or sent until a tool is called, so it starts without a key."""
    tools = _Tools(quiet(ctx))
    server = MCPServer("morta", instructions=_INSTRUCTIONS, version=__version__, log_level="WARNING")
    for name, annotations in (
        ("whoami", _READ_ONLY),
        ("list_hubs", _READ_ONLY),
        ("list_hub_resources", _READ_ONLY),
        ("get_rows", _READ_ONLY),
        ("add_or_update_rows", _WRITES),
        ("open_url", _READ_ONLY),
        ("find_command", _READ_ONLY),
        ("describe_command", _READ_ONLY),
        ("run_command", _WRITES),
    ):
        tool = getattr(tools, name)
        server.add_tool(tool, name=name, description=inspect.getdoc(tool), annotations=annotations)
    return server
