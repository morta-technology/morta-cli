"""Mort (Mortimer), the Morta CLI's character: the logo's three bricks with eyes, shown to people at a terminal only."""

import os
import sys
from collections.abc import Sequence
from typing import TYPE_CHECKING, TextIO

from rich.console import Console, Group, RenderableType
from rich.table import Table
from rich.text import Text

from morta_cli.mascot import art

if TYPE_CHECKING:
    from morta_cli.context import Ctx


def console(stream: TextIO) -> Console:
    """A console for Mort on `stream`, without colour when NO_COLOR is set."""
    return Console(
        file=stream,
        color_system=None if os.environ.get("NO_COLOR") else "auto",
        highlight=False,
        markup=False,
        emoji=False,
    )


def figure(pose: art.Pose, on: Console, *, small: bool = False) -> Text:
    """Mort, in the glyphs and colours `on` can show: the full figure, or the small one."""
    draw = art.mini if small else art.render
    return draw(pose, unicode=art.supports_unicode(on.file), color=art.colour_enabled(on))


def beside(pose: art.Pose, lines: Sequence[RenderableType], on: Console, *, small: bool = False) -> Table:
    """Mort on the left, `lines` on the right, as in the welcome screen."""
    grid = Table.grid(padding=(0, 3 if not small else 2))
    grid.add_column(no_wrap=True)
    grid.add_column(vertical="middle")
    grid.add_row(figure(pose, on, small=small), Group(*lines))
    return grid


def shows_on(ctx: "Ctx", stream: TextIO) -> bool:
    """Mort appears only for people (not agents, --quiet or MORTA_NO_MASCOT) and only on a terminal."""
    return ctx.mascot and stream.isatty()


def say(ctx: "Ctx", pose: art.Pose, message: str, stream: TextIO) -> None:
    """Write `message`, with Mort in `pose` beside it when he shows on `stream`."""
    if not shows_on(ctx, stream):
        stream.write(message + "\n")
        return
    on = console(stream)
    on.print(beside(pose, [Text(message)], on))


def celebrate(ctx: "Ctx", message: str | None = None) -> None:
    """Small Mort, pleased, on stderr when an import or export finishes; nothing when he doesn't show."""
    if not shows_on(ctx, sys.stderr):
        return
    on = console(sys.stderr)
    on.print(beside("success", [Text(message or "Done!")], on, small=True))
