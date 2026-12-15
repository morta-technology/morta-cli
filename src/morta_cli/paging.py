from collections.abc import Iterator
from typing import Any

import httpx

from morta_cli import http, output, responses
from morta_cli.manifest import Operation

_TOKEN_PARAMS = {"token": "next_page_token", "nextPageToken": "nextPageToken"}
_SIZE_PARAMS = {"page_size": "size", "page_perpage": "perPage"}
_SIZE_METADATA = {"page_size": ("size",), "page_perpage": ("perPage", "per_page")}


class Truncated(Exception):
    """Raised after the last row that fits, when more rows exist."""


class RepeatedToken(Exception):
    """The server sent back a page token it had already been given, so following it would never end."""


class Unpaged(Exception):
    """The first response isn't a JSON list (an object, a stream, a file), so there are no pages to join."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__("response is not a list")
        self.response = response


def token_param(op: Operation) -> str | None:
    """The query parameter that carries the page token, for the two token styles."""
    return _TOKEN_PARAMS.get(op.paging or "")


def split_page(resp: httpx.Response) -> tuple[list[Any] | None, dict[str, Any]]:
    """A page's rows (None when the response isn't a JSON list) and its metadata."""
    if not responses.is_json(resp):
        return None, {}
    data, meta = output.unwrap(resp.json())
    return (data if isinstance(data, list) else None), meta


def next_token(meta: dict[str, Any]) -> str | None:
    return meta.get("nextPageToken") or meta.get("next_page_token") or None


def _size_in(op: Operation, meta: dict[str, Any]) -> int:
    """The page size the server reports, under the key its paging style uses; 0 if it doesn't say."""
    for key in _SIZE_METADATA.get(op.paging or "", ()):
        if meta.get(key):
            return int(meta[key])
    return 0


def iterate(
    client: http.Client,
    op: Operation,
    path: str,
    params: dict[str, Any],
    *,
    limit: int | None,
    page_token: str | None,
    single_page: bool = False,
) -> Iterator[Any]:
    """Rows of a paged operation, across pages.

    Raises Truncated once `limit` rows are out and more exist (or, with `single_page`, when a second page has rows;
    token styles know that from the token, page styles fetch the next page to check, as the page size may be unknown).
    Raises RepeatedToken if a page token comes back that was already sent. Raises Unpaged if the first response
    isn't a JSON list.
    """
    token_name = token_param(op)
    size_name = _SIZE_PARAMS.get(op.paging or "")
    token = page_token
    tokens_sent = {page_token} if page_token else set()
    page = int(params.get("page") or 1)
    page_size = int(params[size_name]) if size_name and params.get(size_name) else 0
    sent = 0
    pages = 0
    previous: list[Any] | None = None
    while True:
        query = dict(params)
        if token_name:
            if token:
                query[token_name] = token
                query.pop("page", None)
        else:
            query["page"] = page
        resp = client.request(op.method, path, params=query)
        items, meta = split_page(resp)
        if items is None:
            if previous is None:
                raise Unpaged(resp)
            return
        if items and items == previous:
            return  # the server ignores the page number: the same rows again
        for item in items:
            if (limit is not None and sent >= limit) or (single_page and pages):
                raise Truncated
            yield item
            sent += 1
        pages += 1
        if token_name:
            token = next_token(meta)
            more = token is not None
            if token is not None:
                if token in tokens_sent:
                    raise RepeatedToken
                tokens_sent.add(token)
        else:
            page_size = page_size or _size_in(op, meta) or len(items)
            more = bool(items) and len(items) >= page_size
            page += 1
        previous = items
        if not more:
            return
        if token_name and (single_page or (limit is not None and sent >= limit)):
            raise Truncated
