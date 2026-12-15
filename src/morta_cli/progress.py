import contextlib
import sys
from collections.abc import Callable, Iterator

from rich.progress import BarColumn, Progress, SpinnerColumn, TaskProgressColumn, TextColumn

from morta_cli import mascot
from morta_cli.context import Ctx


def _nothing(_: int) -> None:
    return None


def enabled(ctx: Ctx) -> bool:
    return not (ctx.agent or ctx.quiet or not sys.stderr.isatty())


@contextlib.contextmanager
def counting(ctx: Ctx, description: str, total: int | None) -> Iterator[Callable[[int], None]]:
    """A count of rows done on stderr, as a bar when `total` is known and a spinner when it isn't; yields the
    function that adds to it. Shown to people at a terminal only: not to agents, with --quiet, or when piped."""
    if not enabled(ctx):
        yield _nothing
        return
    columns = (
        [TextColumn("{task.description}"), BarColumn(), TaskProgressColumn(), TextColumn("{task.completed:,} rows")]
        if total
        else [SpinnerColumn(), TextColumn("{task.description}"), TextColumn("{task.completed:,} rows")]
    )
    with Progress(*columns, console=mascot.console(sys.stderr), transient=True) as bar:
        task = bar.add_task(description, total=total)
        yield lambda rows: bar.advance(task, rows)
