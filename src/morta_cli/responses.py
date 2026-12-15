import sys
from typing import Any

import httpx

from morta_cli import context, errors, http, output
from morta_cli.context import Ctx


def is_json(resp: httpx.Response) -> bool:
    return "json" in resp.headers.get("content-type", "").lower()


def get_data(client: http.Client, path: str, params: dict[str, Any] | None = None) -> tuple[Any, dict[str, Any]]:
    """GET `path`, and its JSON split into data and metadata."""
    return output.unwrap(client.request("GET", path, params=params).json())


def _write_raw(resp: httpx.Response) -> None:
    content_type = resp.headers.get("content-type", "").split(";")[0].strip()
    is_text = content_type.startswith("text/")
    if context.stdout_isatty() and not is_text:
        raise errors.CliError(
            "usage",
            2,
            f"The response is {content_type or 'binary data'}, which can't be shown in a terminal",
            hint="Redirect it to a file, e.g. morta ... > output",
        )
    if is_text:
        sys.stdout.write(resp.text)
        return
    sys.stdout.flush()
    sys.stdout.buffer.write(resp.content)
    sys.stdout.buffer.flush()


def deliver(ctx: Ctx, resp: httpx.Response, resource: str | None, *, limit: int | None = None) -> None:
    """Print a response: JSON through the output modes, anything else as it came, nothing for an empty body. A list
    longer than `limit` is cut to it, with a note saying so."""
    if not resp.content:
        return
    if not is_json(resp):
        _write_raw(resp)
        return
    try:
        body = resp.json()
    except ValueError as exc:
        raise errors.CliError("unexpected", 1, "The API sent invalid JSON", status=resp.status_code) from exc
    data, _ = output.unwrap(body)
    total = len(data) if isinstance(data, list) else 0
    if limit is not None and total > limit:
        data = data[:limit]
    output.render(ctx, data, resource=resource)
    if limit is not None and total > limit:
        output.note(ctx, f"Showing {limit} of {total} items.")
