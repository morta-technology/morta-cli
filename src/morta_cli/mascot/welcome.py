"""What bare `morta` shows a person at a terminal: Mort, the version, who is signed in and a few tips."""

import random
import sys
from typing import TextIO

import httpx
from rich.style import Style
from rich.text import Text

from morta_cli import USER_AGENT, __version__, config, errors, mascot
from morta_cli.commands import auth
from morta_cli.context import Ctx
from morta_cli.mascot import art

NAME_TIMEOUT_SECONDS = 3.0
TIPS = [
    'Try "morta user hubs list"',
    'Using Claude or Codex? Run "morta setup"',
    "Paste a Morta link wherever an ID goes",
    "Add --dry-run to see a request before it's sent",
    "Add -o json for data a script can read",
    "Add --help to any command to see its options",
]
TIP_COUNT = 3
NOT_SIGNED_IN = 'Not signed in — run "morta login"'
_ASCII = str.maketrans({"—": "-", "…": "...", "·": "-"})


def _name(api_url: str, key: str) -> str | None:
    """The signed-in person's name, or None on any failure: the welcome never waits long or fails."""
    try:
        resp = httpx.get(
            api_url.rstrip("/") + auth.ME_PATH,
            headers={
                "Authorization": f"Bearer {key}",
                "User-Agent": USER_AGENT,
            },
            timeout=NAME_TIMEOUT_SECONDS,
        )
        user = resp.json().get("data") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    if not isinstance(user, dict):
        return None
    return user.get("name") or user.get("email") or None


def status_line(ctx: Ctx) -> str:
    try:
        key = config.resolve_api_key(ctx.api_key, ctx.profile)
    except errors.CliError:
        return NOT_SIGNED_IN
    name = _name(ctx.profile.api_url, key)
    where = f"on {ctx.profile.region}"
    return f"Signed in as {name} {where}" if name else f"Signed in {where}"


def show(
    ctx: Ctx, *, stream: TextIO | None = None, rng: random.Random | None = None
) -> None:
    out = stream or sys.stdout
    on = mascot.console(out)
    plain = not art.supports_unicode(out)

    def line(text: str, style: Style | None = None) -> Text:
        return Text(text.translate(_ASCII) if plain else text, style or Style())

    status = status_line(ctx)
    tips = (rng or random.Random()).sample(TIPS, TIP_COUNT)
    lines = [
        Text.assemble(
            line("Morta CLI", Style(bold=True, color=art.BLUE)),
            line(f" v{__version__}", Style(dim=True)),
        ),
        line(status, Style(color="yellow") if status == NOT_SIGNED_IN else None),
        Text(""),
        *(
            line(f"· {tip}", Style(dim=True))
            for tip in tips
        ),
        Text(""),
        line('Run "morta --help" for every command', Style(dim=True)),
    ]
    if ctx.mascot:
        on.print(mascot.beside("idle", lines, on))
    else:
        for text in lines:
            on.print(text)
