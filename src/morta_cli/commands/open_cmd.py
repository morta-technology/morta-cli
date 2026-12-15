import urllib.parse
import webbrowser
from typing import Any

import click

from morta_cli import catalogue, errors, output, responses, urls
from morta_cli.commands import options
from morta_cli.context import Ctx

_GET_PATH = {
    "view_id": "/v1/table/views/{}",
    "table_id": "/v1/table/{}",
    "document_id": "/v1/document/{}",
    "hub_id": "/v1/hub/{}",
}
_KIND = {"view_id": "view", "table_id": "table", "document_id": "document", "hub_id": "hub"}
_UNREACHABLE = (3, 4, 5)  # not found, forbidden, not signed in: the link is still worth reporting


def _get_path(link: urls.MortaUrl, kind: str) -> str:
    """The API path that reads what the link opens. The link's path was decoded, so its ID is quoted again as one
    path segment: `a%3Fb` in the link is the ID `a?b`, never a query."""
    return _GET_PATH[kind].format(urllib.parse.quote(getattr(link, kind), safe=""))


def _name_of(ctx: Ctx, kind: str, link: urls.MortaUrl) -> tuple[str | None, str | None]:
    """The name of what the link opens, or why it couldn't be fetched."""
    try:
        data, _ = responses.get_data(ctx.client(), _get_path(link, kind))
    except errors.CliError as err:
        if err.exit_code not in _UNREACHABLE:
            raise
        return None, err.message
    name = data.get("name") or data.get("title") if isinstance(data, dict) else None
    return (str(name) if name else None), None


def _app_url(link: urls.MortaUrl) -> str:
    return f"https://{urls.APP_HOSTS[link.region or 'uk']}{link.path()}"


def parse_link(text: str) -> tuple[urls.MortaUrl, str]:
    """The link and the kind of thing it opens (view_id, table_id, document_id or hub_id)."""
    link = urls.parse_strict(text)
    if link is None:
        raise errors.CliError(
            "usage",
            2,
            "That isn't a Morta link, and an ID alone doesn't say whether it is a Hub, Document, table or view",
            hint="Paste the link from your browser's address bar, e.g. https://app.morta.io/hub/<hub>",
        )
    return link, link.deepest()


def link_info(ctx: Ctx, link: urls.MortaUrl, kind: str) -> tuple[dict[str, Any], str | None]:
    """What the link points at (kind, name, URL and the IDs in it), and why its name couldn't be fetched, if so."""
    info: dict[str, Any] = {"kind": _KIND[kind], "name": None, "url": _app_url(link)}
    info.update({name: getattr(link, name) for name in urls.ID_NAMES if getattr(link, name)})
    info["name"], problem = _name_of(ctx, kind, link)
    return info, problem


@click.command(name="open", help="Show what a Morta link points at, and optionally open it in your browser.")
@options.global_options
@click.argument("link", metavar="URL")
@click.option("--browser", is_flag=True, help="Open the link in your web browser.")
def open_cmd(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    link, kind = parse_link(kwargs["link"])
    if note := urls.region_note(link, ctx.profile.region):
        output.note(ctx, note)
    if ctx.dry_run:
        output.render(ctx, ctx.describe_request("GET", _get_path(link, kind), None, None))
        return
    info, problem = link_info(ctx, link, kind)
    if problem:
        output.note(ctx, f"Couldn't fetch its name: {problem}")
    output.render(ctx, info)
    if kwargs["browser"]:
        webbrowser.open(info["url"])


catalogue.register(
    "open",
    open_cmd,
    example="morta open <url>",
    arguments={"url": "A link to a Hub, Document, table or view, copied from the browser's address bar."},
)
