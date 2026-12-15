"""What `run_command` was asked to do, checked against the operation and turned into a request.

The model names an operation's path values, options and body in its own spelling (`include_total`, `--include-total`,
`includeTotal`); this matches them to the manifest's parameters and builds the request the command line would.
"""

import dataclasses
import re
from typing import Any

import httpx

from morta_cli import body as request_body
from morta_cli import errors, output, paging, responses
from morta_cli.commands import generated
from morta_cli.commands import options as command_options
from morta_cli.manifest import Operation

DEFAULT_ROWS = 100
MAX_ROWS = 1000


def _norm(name: str) -> str:
    """A name as the model might write it: `includeTotal`, `include_total` and `--include-total` are one."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


@dataclasses.dataclass
class Request:
    """What run_command was asked to send, in the operation's own terms."""

    path: str
    query: dict[str, Any]
    payload: Any
    limit: int
    page_token: str | None
    cut: int | None = None  # options.limit on a list that isn't paged: it comes whole and is cut to this


def _path_values(op: Operation, arguments: dict[str, Any]) -> dict[str, str]:
    names = {_norm(p.name): p.name for p in op.params if p.location == "path"}
    given = {names.get(_norm(key)): str(value) for key, value in arguments.items()}
    if None in given or set(given) != set(names.values()):
        raise errors.CliError(
            "validation",
            8,
            f"arguments should be exactly: {', '.join(names.values()) or 'none'}",
            hint="describe_command lists them",
        )
    return {name: value for name, value in given.items() if name}


def _query_input(is_array: bool, value: Any) -> Any:
    """A query value as the CLI takes it: a structured value is sent as JSON text."""

    def encode(item: Any) -> Any:
        return output.dump_json(item) if isinstance(item, (dict, list)) else item

    if is_array:
        return [encode(item) for item in value] if isinstance(value, list) else [encode(value)]
    return encode(value)


def _limit(value: Any) -> int:
    try:
        return max(1, min(int(value), MAX_ROWS))
    except (TypeError, ValueError) as exc:
        raise errors.CliError("validation", 8, f"limit must be a number, not {value!r}") from exc


def prepare(op: Operation, arguments: dict[str, Any], given: dict[str, Any], body: dict[str, Any] | None) -> Request:
    """Check what the model gave against the operation and turn it into a request, as the command line would."""
    kwargs: dict[str, Any] = {
        command_options.dest(command_options.PATH, name): value for name, value in _path_values(op, arguments).items()
    }
    queries = {
        _norm(alias): p
        for p in op.params
        if p.location == "query"
        for alias in (p.name, p.flag, command_options.query_flag(p))
    }
    fields = {_norm(alias): f for f in op.body_fields for alias in (f.name, f.flag)}
    limit, page_token, cut = DEFAULT_ROWS, None, None
    for key, value in given.items():
        norm = _norm(key)
        if op.paging and norm == "limit":
            limit = _limit(value)
        elif op.paging and norm == "all":
            raise errors.CliError(
                "usage",
                2,
                "all isn't available here: it could return millions of rows",
                hint=f"Use limit (up to {MAX_ROWS}), or ask the user to run the command with --all in a terminal",
            )
        elif norm == "pagetoken" and paging.token_param(op):
            page_token = str(value)
        elif norm in queries:
            kwargs[command_options.dest(command_options.QUERY, queries[norm].name)] = _query_input(
                queries[norm].is_array, value
            )
        elif norm in fields:
            kwargs[command_options.dest(command_options.BODY, fields[norm].name)] = value
        elif norm == "limit":
            cut = _limit(value)  # not paged: the whole list comes in one response, so it is cut afterwards
        elif norm == "all":
            pass  # not paged: everything comes anyway
        else:
            names = dict.fromkeys(f.flag.lstrip("-") for f in [*queries.values(), *fields.values()])
            raise errors.CliError(
                "validation", 8, f"Unknown option {key}", hint=f"Options here: {', '.join(names) or 'none'}"
            )
    path_values, query, field_values = command_options.collect(op, kwargs)
    if body is not None and not op.body_schema:
        raise errors.CliError("validation", 8, "This command takes no request body")
    data_arg = None if body is None else output.dump_json(body)
    payload = request_body.build(op, data_arg, field_values) if op.body_schema else None
    return Request(generated.request_path(op, path_values), query, payload, limit, page_token, cut)


def cut_list(payload: dict[str, Any], cut: int | None) -> dict[str, Any]:
    """`payload` with a `data` list longer than `cut` cut to it, saying so."""
    data = payload.get("data")
    if cut is None or not isinstance(data, list) or len(data) <= cut:
        return payload
    note = f"Showing {cut} of {len(data)} items; raise options.limit (up to {MAX_ROWS}) for more."
    return {**payload, "data": data[:cut], "count": cut, "total": len(data), "truncated": True, "note": note}


def response_data(resp: httpx.Response) -> dict[str, Any]:
    if not resp.content:
        return {"ok": True, "status": resp.status_code}
    content_type = resp.headers.get("content-type", "")
    if responses.is_json(resp):
        data, meta = output.unwrap(resp.json())
        return {"data": data, **({"metadata": meta} if meta else {})}
    if content_type.lower().startswith("text/"):
        return {"data": resp.text}
    raise errors.CliError(
        "usage",
        2,
        f"The response is {content_type.split(';')[0] or 'binary data'}, which can't be shown here",
        hint="Ask the user to run the command in a terminal and redirect it to a file",
    )
