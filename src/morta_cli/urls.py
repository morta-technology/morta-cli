import dataclasses
import re
import urllib.parse

import click

from morta_cli import context, errors, output

APP_HOSTS: dict[str, str] = {
    "uk": "app.morta.io",
    "ca": "app.ca.morta.io",
    "staging": "app.staging.morta.io",
    "dev": "app.dev.morta.io",
}
_REGION_BY_HOST = {host: region for region, host in APP_HOSTS.items()}

# (route pattern, which ID each capture group holds); the legacy /project and /process routes still resolve
_ROUTES: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(pattern), kinds)
    for pattern, kinds in (
        (r"/(?:hub|project)/([^/]+)", ("hub_id",)),
        (r"/(?:hub|project)/([^/]+)/(?:settings|relationships)", ("hub_id",)),
        (r"/(?:hub|project)/([^/]+)/(?:document|process)/([^/]+)", ("hub_id", "document_id")),
        (r"/(?:hub|project)/([^/]+)/table/([^/]+)", ("hub_id", "table_id")),
        (r"/(?:hub|project)/([^/]+)/table/([^/]+)/view/([^/]+)", ("hub_id", "table_id", "view_id")),
        (r"/(?:hub|project)/([^/]+)/view/([^/]+)", ("hub_id", "view_id")),
    )
]
_KIND_OF_PARAM = {
    "hub_id": "hub_id",
    "project_id": "hub_id",
    "document_id": "document_id",
    "process_id": "document_id",
    "table_id": "table_id",
    "view_id": "view_id",
}
_NAMES = {"hub_id": "Hub", "document_id": "Document", "table_id": "table", "view_id": "view"}
ID_NAMES = ("hub_id", "document_id", "table_id", "view_id")
_DEEPEST_FIRST = tuple(reversed(ID_NAMES))
_SHAPES = (
    "a Hub (/hub/<hub>, or its settings or relationships), a Document (/hub/<hub>/document/<document>), "
    "a table (/hub/<hub>/table/<table>) or a view (/hub/<hub>/table/<table>/view/<view>)"
)


@dataclasses.dataclass
class MortaUrl:
    hub_id: str | None
    document_id: str | None
    table_id: str | None
    view_id: str | None
    region: str | None

    def deepest(self) -> str:
        """The kind of thing the link opens: view_id, table_id, document_id or hub_id."""
        return next(kind for kind in _DEEPEST_FIRST if getattr(self, kind))

    def path(self) -> str:
        """The app path of this link, in its current (non-legacy) form. The IDs were decoded from the link, so each
        is quoted again as one path segment: the ID `a?b` (`a%3Fb` in the link) never becomes a query."""
        segments = [
            ("hub", self.hub_id),
            ("document", self.document_id),
            ("table", self.table_id),
            ("view", self.view_id),
        ]
        return "".join(f"/{name}/{urllib.parse.quote(value, safe='')}" for name, value in segments if value)


def _app_path(url: str) -> tuple[str | None, str] | None:
    """The region and path (still encoded) of a link to the Morta app (any page of it), or None when `url` is not
    one. A link to one of the Morta sites has its region; a full http(s) link to any other address (the app run
    locally, or on a test stack) has none, and counts only when its path is a Morta page's (see `parse`)."""
    text = url.strip()
    scheme_given = "://" in text
    if not scheme_given:
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not host:
        return None
    region = _REGION_BY_HOST.get(host)
    if region is None and not scheme_given:
        return None
    return region, parts.path.rstrip("/")


def parse(url: str) -> MortaUrl | None:
    """The IDs in a link to a Hub, Document, table or view in the Morta app, or None when `url` is not one (query and
    fragment are ignored)."""
    found = _app_path(url)
    if found is None:
        return None
    region, path = found
    for pattern, kinds in _ROUTES:
        if match := pattern.fullmatch(path):
            ids = dict.fromkeys(ID_NAMES)
            # matched on the encoded path, so an encoded `/` stays inside its ID; then each ID is decoded
            ids.update(zip(kinds, (urllib.parse.unquote(group) for group in match.groups())))
            return MortaUrl(region=region, **ids)
    return None


def parse_strict(url: str) -> MortaUrl | None:
    """`parse`, except that a link to a page of the Morta app with no Hub, Document, table or view in it is a usage
    error naming it, not None."""
    found = parse(url)
    app_path = _app_path(url)
    if found is None and app_path is not None and app_path[0] is not None:
        raise errors.CliError(
            "usage",
            2,
            f"That Morta link isn't to a Hub, Document, table or view: {url.strip()}",
            hint=f"Use a link to {_SHAPES}, or pass the ID",
        )
    return found


def _active_ctx() -> context.Ctx | None:
    """The Ctx of the running command with its own global options merged in, else the root's."""
    click_ctx = click.get_current_context(silent=True)
    if click_ctx is None:
        return None
    found = click_ctx.meta.get(context.LEAF_CTX_META_KEY) or click_ctx.find_root().obj
    return found if isinstance(found, context.Ctx) else None


def region_note(link: MortaUrl, signed_in_to: str) -> str | None:
    """A warning when the link is from another Morta site than the one the key is for."""
    if link.region is None or link.region == signed_in_to:
        return None
    return f"That link is from the {link.region} site; you're signed in to {signed_in_to}."


def id_param_of_field(field: str) -> str | None:
    """The ID parameter a request body field holds, by the end of its name: `projectId` is a hub_id,
    `sourceTableId` a table_id; None for any other field."""
    snake = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", field).lower()
    return next((name for name in _KIND_OF_PARAM if snake == name or snake.endswith("_" + name)), None)


def resolve_id(param_name: str, value: str) -> str:
    """Swap a pasted Morta link for the ID the parameter wants. A link to a Morta page with no such ID is a usage
    error; anything that is not a Morta link (an ID, or a link to another site) passes through for the API to judge."""
    kind = _KIND_OF_PARAM.get(param_name)
    if kind is None:
        return value
    parsed = parse_strict(value)
    if parsed is None:
        return value
    found = getattr(parsed, kind)
    if not found:
        raise errors.CliError(
            "usage",
            2,
            f"That link points to a {_NAMES[parsed.deepest()]}, not a {_NAMES[kind]}.",
            hint=f"Paste a link to a {_NAMES[kind]}, or pass its ID",
        )
    if (active := _active_ctx()) and (note := region_note(parsed, active.profile.region)):
        output.note(active, note)
    return found
