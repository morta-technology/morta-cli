import dataclasses
import functools
import mimetypes
import os
import pathlib
import re
import urllib.parse
from collections.abc import Callable
from typing import Any

import click

from morta_cli import body, context, errors, manifest as manifest_module, output, paging, responses, sensitive, urls
from morta_cli.commands import options
from morta_cli.context import Ctx
from morta_cli.manifest import Manifest, Operation

DEFAULT_LIMIT = 1000
MANIFEST_ENV = "MORTA_MANIFEST"
MISSING_MANIFEST_NOTE = 'No command manifest found; run "python -m morta_cli.build …" to generate one'

# Called as `resolve_id(parameter_name, value)`: a pasted Morta link becomes the ID the parameter wants.
resolve_id: Callable[[str, str], str] = urls.resolve_id


@dataclasses.dataclass
class _Alias:
    """An old or alternative command name: runs the operation, is left out of listings."""

    op: Operation


class LazyGroup(click.Group):
    """A command group over a nested dict of Operations; a command is built only when it is looked up."""

    def __init__(self, name: str, tree: dict[str, Any]) -> None:
        super().__init__(name=name, help=f"Commands for {name}.", invoke_without_command=True, callback=_show_help)
        self._tree = tree
        self._built: dict[str, click.Command] = {}

    def list_commands(self, ctx: click.Context) -> list[str]:
        return sorted(name for name, node in self._tree.items() if not isinstance(node, _Alias))

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        if cmd_name not in self._built and cmd_name in self._tree:
            self._built[cmd_name] = _build(cmd_name, self._tree[cmd_name])
        return self._built.get(cmd_name)


@click.pass_context
def _show_help(ctx: click.Context) -> None:
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


def _build(name: str, node: Any) -> click.Command:
    if isinstance(node, dict):
        return LazyGroup(name, node)
    if isinstance(node, _Alias):
        command = make_command(node.op)
        command.hidden = True
        return command
    return make_command(node)


def request_path(op: Operation, values: dict[str, str]) -> str:
    """The operation's path with each parameter filled in; a pasted Morta link stands for its ID."""
    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        return urllib.parse.quote(resolve_id(name, values[name]), safe="")

    return re.sub(r"\{([^}]+)\}", substitute, op.path)


def _confirm(ctx: Ctx, op: Operation) -> None:
    if ctx.yes or ctx.dry_run:
        return
    question = f"{op.summary.rstrip('.?') or 'Continue'}? This can't be undone."
    if ctx.agent or not context.stdin_isatty():
        raise errors.CliError(
            "usage", 2, f"Refusing to run without confirmation: {question}", hint="Re-run with --yes to confirm"
        )
    if not click.confirm(question, default=False):
        raise errors.CliError("usage", 2, "Cancelled; nothing was changed")


def _refuse_unconfirmed_secret(ctx: Ctx) -> None:
    """An agent reads a secret only with --yes, the user's go-ahead; a person at a terminal is not asked."""
    if ctx.yes or ctx.dry_run:
        return
    raise errors.CliError(
        "usage",
        2,
        "Refusing to run without confirmation: the response holds a secret (an API key, a Hub's secrets, or its "
        "webhooks' custom headers)",
        hint="Check the user wants it shown, then re-run with --yes",
    )


def _upload(op: Operation, path: str) -> dict[str, Any]:
    properties = (op.body_schema or {}).get("properties", {})
    field = next((name for name, prop in properties.items() if prop.get("format") == "binary"), "file")
    try:
        content = pathlib.Path(path).read_bytes()  # read up front: the client retries, a stream would be spent
    except OSError as exc:
        raise errors.CliError("usage", 2, f"Couldn't read {path}: {exc}") from exc
    name = pathlib.Path(path).name
    return {field: (name, content, mimetypes.guess_type(name)[0] or "application/octet-stream")}


def _form(op: Operation, fields: dict[str, Any]) -> dict[str, str] | None:
    """An upload's other fields, sent as form fields beside the file; a required one left out is a usage error."""
    missing = [f.flag for f in op.body_fields if f.required and fields.get(f.name) is None]
    if missing:
        raise errors.CliError("usage", 2, f"Missing {', '.join(missing)}: this upload needs {'them' if len(missing) > 1 else 'it'}")
    form = {
        name: ("true" if value else "false") if isinstance(value, bool) else str(value)
        for name, value in fields.items()
        if value is not None
    }
    return form or None


def _limit_or_all(kwargs: dict[str, Any]) -> tuple[int | None, bool]:
    limit, everything = kwargs.get("limit"), bool(kwargs.get("all_pages"))
    if limit is not None and everything:
        raise errors.CliError("usage", 2, "--limit and --all can't be used together")
    return limit, everything


def _fetch_paged(ctx: Ctx, op: Operation, path: str, query: dict[str, Any], kwargs: dict[str, Any]) -> None:
    limit, everything = _limit_or_all(kwargs)
    first_page_only = ctx.output == "table" and limit is None and not everything
    cap = None if everything or first_page_only else (limit or DEFAULT_LIMIT)
    rows: list[Any] = []
    truncated = repeated = False
    try:
        with ctx.working(_label(op)):
            for row in paging.iterate(
                ctx.client(), op, path, query, limit=cap, page_token=kwargs.get("page_token"), single_page=first_page_only
            ):
                rows.append(row)
    except KeyboardInterrupt:
        output.note(ctx, f"Interrupted after fetching {len(rows):,} rows; nothing was printed.")
        raise
    except paging.Truncated:
        truncated = True
    except paging.RepeatedToken:
        repeated = True
    except paging.Unpaged as unpaged:
        responses.deliver(ctx, unpaged.response, _resource(op))
        return
    output.render(ctx, rows, resource=_resource(op))
    if repeated:
        output.note(ctx, "Stopped paging: the server repeated a page token.")
    elif truncated:
        first = "Showing the first page; use --all for everything."
        output.note(ctx, first if first_page_only else f"Showing {cap} rows; use --all for everything.")


def _label(op: Operation) -> str:
    return op.summary.rstrip(".") or " ".join(op.command)


def _resource(op: Operation) -> str | None:
    return op.command[0] if len(op.command) == 2 else None


def _run(op: Operation, ctx: Ctx, kwargs: dict[str, Any]) -> None:
    path_values, query, fields = options.collect(op, kwargs)
    payload = None if op.multipart or not op.body_schema else body.build(op, kwargs.get("data"), fields)
    files = _upload(op, kwargs["file"]) if op.multipart and kwargs.get("file") else None
    form = _form(op, fields) if op.multipart else None
    path = request_path(op, path_values)
    if op.destructive:
        _confirm(ctx, op)
    elif ctx.agent and sensitive.reveals_secret(op):
        _refuse_unconfirmed_secret(ctx)
    token = kwargs.get("page_token")
    if token and (name := paging.token_param(op)):
        query[name] = token
    if ctx.dry_run:
        request = ctx.describe_request(op.method, path, query or None, payload)
        if files:
            field, (filename, content, _) = next(iter(files.items()))
            request["file"] = {"field": field, "name": filename, "bytes": len(content)}
        if form:
            request["form"] = form
        output.render(ctx, request)
    elif op.paging:
        _fetch_paged(ctx, op, path, query, kwargs)
    else:
        limit, _ = _limit_or_all(kwargs)
        with ctx.working(_label(op)):
            resp = ctx.client().request(op.method, path, params=query or None, json=payload, files=files, data=form)
        responses.deliver(ctx, resp, _resource(op), limit=limit)


def make_command(op: Operation) -> click.Command:
    def callback(**kwargs: Any) -> None:
        _run(op, options.resolve_ctx(kwargs), kwargs)

    summary = op.summary or " ".join(op.command)
    return click.Command(
        name=op.command[-1],
        params=options.build(op),
        callback=callback,
        help="\n\n".join(part for part in (summary, op.description.strip()) if part),
        short_help=summary,
    )


def _tree(manifest: Manifest) -> dict[str, Any]:
    tree = manifest.groups()
    for op in manifest.operations:
        for alias in op.aliases:
            node = tree
            for word in alias[:-1]:
                node = node.setdefault(word, {})
                if not isinstance(node, dict):
                    break
            else:
                node.setdefault(alias[-1], _Alias(op))
    return tree


def manifest() -> Manifest:
    """The loaded manifest (see `root` for where it comes from), for commands written by hand."""
    path = os.environ.get(MANIFEST_ENV)
    try:
        return manifest_module.load_manifest(pathlib.Path(path) if path else None)
    except FileNotFoundError as exc:
        raise errors.CliError("unexpected", 1, MISSING_MANIFEST_NOTE) from exc


@functools.lru_cache(maxsize=None)
def _root(manifest_path: str | None) -> LazyGroup | None:
    try:
        manifest = manifest_module.load_manifest(pathlib.Path(manifest_path) if manifest_path else None)
    except FileNotFoundError:
        return None
    return LazyGroup("morta", _tree(manifest))


def root() -> LazyGroup | None:
    """The generated command tree, or None when no manifest has been built.

    Tests and dev checkouts can point MORTA_MANIFEST at a manifest file instead of the packaged one.
    """
    return _root(os.environ.get(MANIFEST_ENV) or None)
