"""The spinner shown on stderr while a request runs: Mort glancing left and right, with a building verb."""

import random
import time
from collections.abc import Callable
from types import TracebackType

from rich.console import Console
from rich.live import Live
from rich.style import Style
from rich.table import Table
from rich.text import Text

from morta_cli.mascot import art

VERBS = [
    "Laying bricks…",
    "Mixing mortar…",
    "Pointing…",
    "Levelling…",
    "Checking the plumb line…",
    "Shuttering…",
    "Topping out…",
]
WAITING_VERB = "Waiting for the site to clear…"
FRAMES_PER_SECOND = 8
GLANCE_SECONDS = 0.5
VERB_SECONDS = 2.0
MIN_WAITING_SECONDS = 1.0  # long enough to read, even when the server asks for no wait at all


class Spinner:
    """A context manager that draws small Mort and a line of progress on a terminal console, and does nothing on any
    other."""

    def __init__(
        self,
        console: Console,
        verbs: list[str] = VERBS,
        *,
        label: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._console = console
        self._verbs = verbs
        self._label = label
        self._clock = clock
        self._first_verb = random.randrange(len(verbs))
        self._unicode = art.supports_unicode(console.file)
        self._color = art.colour_enabled(console)
        self._started = clock()
        self._waiting_until = 0.0
        self._live: Live | None = None

    def __enter__(self) -> "Spinner":
        self._started = self._clock()
        if self._console.is_terminal:
            self._live = Live(
                self,
                console=self._console,
                refresh_per_second=FRAMES_PER_SECOND,
                transient=True,
                redirect_stdout=False,
                redirect_stderr=False,
            )
            self._live.start(refresh=True)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def waiting(self, seconds: float) -> None:
        """Show the waiting pose while the client backs off for `seconds`."""
        self._waiting_until = self._clock() + max(seconds, MIN_WAITING_SECONDS)
        if self._live is not None:
            self._live.refresh()

    def _is_waiting(self) -> bool:
        return self._clock() < self._waiting_until

    @property
    def pose(self) -> art.Pose:
        if self._is_waiting():
            return "waiting"
        glances = int((self._clock() - self._started) / GLANCE_SECONDS)
        return "think_left" if glances % 2 == 0 else "think_right"

    @property
    def verb(self) -> str:
        if self._is_waiting():
            return WAITING_VERB
        turns = int((self._clock() - self._started) / VERB_SECONDS)
        return self._verbs[(self._first_verb + turns) % len(self._verbs)]

    def line(self) -> Text:
        seconds = int(self._clock() - self._started)
        detail = f"{self._label} · {seconds}s" if self._label else f"{seconds}s"
        if not self._unicode:
            detail = detail.replace("·", "-")
        verb = self.verb if self._unicode else self.verb.replace("…", "...")
        return Text.assemble(
            (verb, Style(bold=True)),
            " ",
            (f"({detail})", Style(dim=True)),
        )

    def frame(self) -> Table:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(no_wrap=True)
        grid.add_column(vertical="middle")
        grid.add_row(art.mini(self.pose, unicode=self._unicode, color=self._color), self.line())
        return grid

    def __rich__(self) -> Table:
        return self.frame()
