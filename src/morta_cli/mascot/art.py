"""Mort, the Morta CLI's character, drawn in a terminal: the Morta logo's three solid bricks, in its blue, with two
eyes on the top brick. Where the eyes look says what he's doing; the bricks never change. Each cell of the Unicode
figure is a 2×2 grid of quarter-blocks, so the bricks keep the logo's proportions.
"""

from collections.abc import Callable
from typing import Literal, TextIO

from rich.console import Console
from rich.style import Style
from rich.text import Text

Pose = Literal[
    "idle", "think_left", "think_right", "success", "error", "wave", "waiting"
]
POSES: tuple[Pose, ...] = (
    "idle",
    "think_left",
    "think_right",
    "success",
    "error",
    "wave",
    "waiting",
)

BLUE = "#3D82FD"  # the logo's
WHITE = "#FFFFFF"

# Rows of the Unicode and ASCII figures that each bar of the body covers, for the standing poses.
BAR_ROWS = {"top": (0, 1), "middle": (3, 4), "bottom": (6, 7)}
ASCII_BAR_ROWS = {"top": (0,), "middle": (2,), "bottom": (4,)}

_PROBE = "█▟▙●◠×–"
_QUADRANTS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"  # indexed by TL=1, TR=2, BL=4, BR=8


# Each stream's encoding before the CLI switched it to UTF-8, by id; the stream is kept so its id stays its own.
_ORIGINAL_ENCODINGS: dict[int, tuple[TextIO, str]] = {}


def remember_encoding(stream: TextIO) -> None:
    """Note what the terminal took before the stream is switched to UTF-8: Mort is drawn for the terminal."""
    encoding = getattr(stream, "encoding", None)
    if encoding:
        _ORIGINAL_ENCODINGS[id(stream)] = (stream, encoding)


def supports_unicode(stream: TextIO) -> bool:
    """Whether the stream's terminal can show the block glyphs Mort is drawn with."""
    remembered = _ORIGINAL_ENCODINGS.get(id(stream))
    encoding = remembered[1] if remembered else getattr(stream, "encoding", None) or "ascii"
    try:
        _PROBE.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return False
    return True


def colour_enabled(console: Console) -> bool:
    return console.color_system is not None and not console.no_color


class _Canvas:
    """A grid of cells, each 2×2 quarter-blocks."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        self._dots: list[list[str | None]] = [
            [None] * (cols * 2) for _ in range(rows * 2)
        ]

    def fill(self, x0: int, y0: int, x1: int, y1: int, colour: str) -> None:
        """Fill quarter-blocks x0..x1-1, y0..y1-1."""
        for y in range(y0, y1):
            for x in range(x0, x1):
                self._dots[y][x] = colour

    def _cell(self, row: int, col: int) -> list[str | None]:
        return [
            self._dots[row * 2 + dy][col * 2 + dx] for dy in (0, 1) for dx in (0, 1)
        ]

    def render(self, *, color: bool) -> Text:
        text = Text()
        for row in range(self.rows):
            cells = [self._render_cell(row, col, color=color) for col in range(self.cols)]
            while cells and cells[-1].plain == " " and not cells[-1].style:  # a styled space is part of a bar
                cells.pop()
            for cell in cells:
                text.append_text(cell)
            if row < self.rows - 1:
                text.append("\n")
        return text

    def _render_cell(self, row: int, col: int, *, color: bool) -> Text:
        dots = self._cell(row, col)
        if not color:  # one colour: the eyes are holes in the brick
            dots = [dot if dot == BLUE else None for dot in dots]
        present = [dot for dot in dots if dot]
        if not present:
            return Text(" ")
        if len(present) == 4 and set(present) == {BLUE}:
            # A whole cell of brick is a space on the brick's colour: backgrounds tile edge to edge, so a brick is
            # solid, with no seam between its rows.
            return Text(" ", Style(bgcolor=BLUE) if color else Style(reverse=True))
        if WHITE in present and BLUE in present:  # an eye drawn on the brick
            return Text(_QUADRANTS[_mask(dots, lambda dot: dot == WHITE)], Style(color=WHITE, bgcolor=BLUE))
        # The brick's top or bottom edge: the brick's part of the cell in its colour, and the rest left to the
        # terminal's own background, so the gap between two bricks is exactly the background.
        return Text(_QUADRANTS[_mask(dots, bool)], Style(color=BLUE) if color else Style())


def _mask(dots: list[str | None], keep: Callable[[str | None], bool]) -> int:
    return sum(1 << index for index, dot in enumerate(dots) if keep(dot))


# Mort is the logo's three bricks, each a solid block of whole cells with an empty line between them, the middle one
# set to the right. Placed in quarter-blocks (two across and two down in each cell), the full figure's bricks are 10
# cells by 2 rows with the middle one 3 cells to the right; the small one's are 5 cells by 1 row, the middle one 2
# cells to the right. Only the eyes, on the top brick, change with what he is doing.
_Size = Literal["full", "small"]
_BRICK = {"full": (20, 4, 2, 6), "small": (10, 2, 2, 4)}  # width, height, gap, the middle one's offset
_EYE_WIDTH, _EYE_SPACING = 2, 6  # the full figure's, in quarter-blocks
# Each pose's eyes on the full figure: the left eye's left edge (the right one is _EYE_SPACING further on), and the
# rows they cover, in quarter-blocks from the top brick's top left.
_EYES: dict[Pose, tuple[int, int, int]] = {
        "idle": (6, 1, 3),
        "think_left": (4, 1, 3),
        "think_right": (8, 1, 3),
        "success": (6, 1, 2),  # looking up, pleased
        "wave": (8, 1, 2),  # up and to the right, at you
        "error": (6, 2, 3),  # half shut
        "waiting": (4, 2, 3),  # looking down and away, passing the time
}
# The small figure's top brick is one row of 5 cells, too short for block eyes: they are glyphs, at these cells.
_SMALL_EYES: dict[Pose, tuple[str, int]] = {
    "idle": ("●", 1),
    "think_left": ("●", 0),
    "think_right": ("●", 2),
    "success": ("◠", 1),
    "wave": ("◠", 2),
    "error": ("×", 1),
    "waiting": ("–", 1),
}


def _unicode(pose: Pose, size: _Size, *, color: bool) -> Text:
    width, height, gap, offset = _BRICK[size]
    total = 3 * height + 2 * gap
    canvas = _Canvas((width + offset + 1) // 2, (total + 1) // 2)
    canvas.fill(0, 0, width, height, BLUE)
    canvas.fill(offset, height + gap, offset + width, 2 * height + gap, BLUE)
    canvas.fill(0, 2 * (height + gap), width, total, BLUE)
    if size == "small":
        figure = canvas.render(color=color)
        rows = figure.split("\n")
        return Text("\n").join([_small_top_brick(pose, width // 2, color=color), *rows[1:]])
    left, top, bottom = _EYES[pose]
    for x in (left, left + _EYE_SPACING):
        canvas.fill(x, top, x + _EYE_WIDTH, bottom, WHITE)
    return canvas.render(color=color)


def _small_top_brick(pose: Pose, cells: int, *, color: bool) -> Text:
    glyph, left = _SMALL_EYES[pose]
    brick = Style(bgcolor=BLUE) if color else Style(reverse=True)
    eye = Style(color=WHITE, bgcolor=BLUE) if color else Style(reverse=True)
    text = Text()
    for col in range(cells):
        text.append(glyph if col in (left, left + 2) else " ", eye if col in (left, left + 2) else brick)
    return text


# The ASCII figure, at both sizes: the same three bricks, with the eyes on the top one.
_ASCII_EYES: dict[Pose, str] = {
    "idle": "  o  o  ",
    "wave": "   ^  ^ ",
    "think_left": " o  o   ",
    "think_right": "   o  o ",
    "success": "  ^  ^  ",
    "error": "  x  x  ",
    "waiting": "  -  -  ",
}


def _ascii(pose: Pose, *, color: bool) -> Text:
    lines: list[list[tuple[str, str | None]]] = [
        [("[", BLUE), (_ASCII_EYES[pose], None), ("]", BLUE)],
        [],
        [("   [========]", BLUE)],
        [],
        [("[========]", BLUE)],
    ]
    text = Text()
    for index, segments in enumerate(lines):
        for chars, colour in segments:
            text.append(chars, Style(color=colour) if color and colour else Style())
        if index < len(lines) - 1:
            text.append("\n")
    return text


def render(pose: Pose, *, unicode: bool, color: bool) -> Text:
    """Mort, for the welcome screen and beside a message."""
    return _unicode(pose, "full", color=color) if unicode else _ascii(pose, color=color)


def mini(pose: Pose, *, unicode: bool, color: bool) -> Text:
    """Mort, smaller, beside the spinner, an error or a finished job."""
    return _unicode(pose, "small", color=color) if unicode else _ascii(pose, color=color)
