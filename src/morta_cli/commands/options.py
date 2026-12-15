import re
from collections.abc import Callable
from typing import Any

import click

from morta_cli import context, paging, urls
from morta_cli.manifest import BodyField, Operation, Param

PATH, QUERY, BODY = "p_", "q_", "b_"
DATA_HELP = "JSON request body: a JSON string, @file.json, or - to read stdin. Field flags override matching keys."
_TYPES: dict[str, click.ParamType] = {"integer": click.INT, "number": click.FLOAT}


GLOBAL = "g_"
GLOBAL_FLAGS = frozenset(
    {"--output", "--fields", "--quiet", "--dry-run", "--yes", "--profile", "--region", "--api-key"}
)


def global_params() -> list[click.Parameter]:
    """The root's global options, for a command to accept after its own name too; the leaf's value wins."""
    return [
        click.Option(["--profile", GLOBAL + "profile"], help="Profile to use (default: MORTA_PROFILE or 'default')."),
        click.Option(
            ["--region", GLOBAL + "region"], type=context.RegionType(), help="Region to talk to; overrides the profile."
        ),
        click.Option(
            ["--api-key", GLOBAL + "api_key"], help="API key to use instead of MORTA_API_KEY or the saved key."
        ),
        click.Option(
            ["--output", "-o", GLOBAL + "output"],
            type=click.Choice(context.OUTPUT_MODES),
            help="Output format (default: table, or json when piped).",
        ),
        click.Option(["--fields", GLOBAL + "fields"], help="Comma-separated fields to show, e.g. name,owner.name."),
        click.Option(["--quiet", "-q", GLOBAL + "quiet"], is_flag=True, help="Suppress progress and status messages."),
        click.Option(["--yes", "-y", GLOBAL + "yes"], is_flag=True, help="Skip confirmation prompts."),
        click.Option(
            ["--dry-run", GLOBAL + "dry_run"],
            is_flag=True,
            help="Show the request that would be sent, without sending it.",
        ),
    ]


def global_options(f: Callable[..., Any]) -> Callable[..., Any]:
    """Decorator form of `global_params` for hand-written commands; pair it with `resolve_ctx` in the callback."""
    attached = f.__dict__.setdefault("__click_params__", [])
    attached.extend(reversed(global_params()))
    return f


def resolve_ctx(kwargs: dict[str, Any]) -> context.Ctx:
    """The Ctx with the options this command took itself (the `g_` entries of its kwargs) merged over the root's."""
    leaf = {name: kwargs.get(GLOBAL + name) for name in context.GLOBAL_OPTION_NAMES}
    click_ctx = click.get_current_context()
    merged = context.merge_globals(click_ctx, leaf)
    click_ctx.meta[context.LEAF_CTX_META_KEY] = merged  # for code that can't take it as an argument, e.g. urls
    return merged


def dest(prefix: str, name: str) -> str:
    return prefix + re.sub(r"\W", "_", name)


def _type(kind: str, enum: list[str] | None) -> click.ParamType:
    return click.Choice(enum) if enum else _TYPES.get(kind, click.STRING)


def _option(
    flag: str,
    target: str,
    kind: str,
    enum: list[str] | None,
    help: str,
    *,
    required: bool = False,
    multiple: bool = False,
) -> click.Option:
    if kind == "boolean" and not multiple:
        return click.Option([f"{flag}/--no-{flag[2:]}", target], default=None, help=help)
    return click.Option([flag, target], type=_type(kind, enum), required=required, multiple=multiple, help=help)


def query_flag(param: Param) -> str:
    """The spec's flag, renamed `--query-<name>` when it would collide with a global option."""
    return f"--query-{param.flag[2:]}" if param.flag in GLOBAL_FLAGS else param.flag


def _query_option(param: Param) -> click.Option:
    target = dest(QUERY, param.name)
    return _option(
        query_flag(param),
        target,
        param.type,
        param.enum,
        param.description,
        required=param.required,
        multiple=param.is_array,
    )


def _body_option(field: BodyField) -> click.Option:
    return _option(field.flag, dest(BODY, field.name), field.type, field.enum, field.description)


def _paging_options(op: Operation) -> list[click.Parameter]:
    options: list[click.Parameter] = [
        click.Option(
            ["--limit", "limit"],
            type=click.IntRange(min=1),
            help="Most rows to fetch across pages (default 1000; the first page only in a table).",
        ),
        click.Option(["--all", "all_pages"], is_flag=True, help="Fetch every page."),
    ]
    if paging.token_param(op):
        options.append(click.Option(["--page-token", "page_token"], help="Continue from this page token."))
    return options


def _list_options(op: Operation) -> list[click.Parameter]:
    """--limit and --all on a list that isn't paged, so a command line written for a paged one still works."""
    taken = {p.flag for p in op.params} | {f.flag for f in op.body_fields}
    if taken & {"--limit", "--all"}:
        return []
    return [
        click.Option(
            ["--limit", "limit"],
            type=click.IntRange(min=1),
            help="Most items to show. This list isn't paged: it comes in one response, which is cut to N.",
        ),
        click.Option(
            ["--all", "all_pages"],
            is_flag=True,
            help="Show every item, which this list always does: it isn't paged.",
        ),
    ]


def build(op: Operation) -> list[click.Parameter]:
    """Arguments and options for one operation, in the order they show in --help."""
    params: list[click.Parameter] = []
    for param in op.params:
        if param.location == "path":
            params.append(click.Argument([dest(PATH, param.name)], metavar=param.name.upper()))
    skipped = paging.token_param(op)
    params += [_query_option(p) for p in op.params if p.location == "query" and p.name != skipped]
    if op.multipart:
        file_type = click.Path(exists=True, dir_okay=False)
        params.append(
            click.Option(["--file", "file"], type=file_type, required=op.body_required, help="File to upload.")
        )
        params += [_body_option(f) for f in op.body_fields if f.flag not in GLOBAL_FLAGS]  # sent as form fields
    elif op.body_schema:
        params += [_body_option(f) for f in op.body_fields if f.flag not in GLOBAL_FLAGS]
        params.append(click.Option(["--data", "data"], help=DATA_HELP))
    if op.paging:
        params += _paging_options(op)
    elif op.lists:
        params += _list_options(op)
    return params + global_params()


def _query_value(param: Param, value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    return list(value) if param.is_array else value


def collect(op: Operation, kwargs: dict[str, Any]) -> tuple[dict[str, str], dict[str, Any], dict[str, Any]]:
    """Path values, query parameters and body fields from the parsed command line, by their API names."""
    path = {p.name: kwargs[dest(PATH, p.name)] for p in op.params if p.location == "path"}
    query: dict[str, Any] = {}
    for param in op.params:
        value = kwargs.get(dest(QUERY, param.name))
        if param.location == "query" and value is not None and value != ():
            query[param.name] = _query_value(param, value)
    body = {f.name: _body_value(f.name, kwargs.get(dest(BODY, f.name))) for f in op.body_fields}
    return path, query, body


def _body_value(name: str, value: Any) -> Any:
    """A body field's value, with a Morta link given for an ID field (`projectId`, `sourceTableId`) swapped for
    the ID the field wants, as path arguments are; anything else passes through."""
    param = urls.id_param_of_field(name)
    return urls.resolve_id(param, value) if param and isinstance(value, str) else value
