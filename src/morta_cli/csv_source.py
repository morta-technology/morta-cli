"""Reading a CSV file as Excel and other tools write it: with or without a byte-order mark, comma, semicolon or tab
separated, in UTF-8 or Windows-1252, and with blank rows left in."""

import collections
import csv
import dataclasses
import io
import itertools
import pathlib
from collections.abc import Iterator

from morta_cli import errors

DELIMITERS = (",", ";", "\t")
_FALLBACK_ENCODING = "cp1252"
_CHUNK = 1 << 20
_SNIFFED_LINES = 20


def _empty(path: pathlib.Path) -> errors.CliError:
    return errors.CliError("validation", 8, f"{path.name} is empty", hint="The first row must name the columns")


def _detect_encoding(path: pathlib.Path) -> str:
    """utf-8-sig (which also reads a file with no byte-order mark), else Windows-1252, which is what Excel saves
    a plain "CSV" as on Windows."""
    try:
        with path.open(encoding="utf-8-sig") as handle:
            while handle.read(_CHUNK):
                pass
    except UnicodeDecodeError:
        return _FALLBACK_ENCODING
    return "utf-8-sig"


def _consistency(sample: str, delimiter: str) -> tuple[bool, int, int]:
    """How well `delimiter` splits the sample into rows of one width: (splits at all, rows of the usual width,
    that width). Commas inside text are uneven from row to row, so they score below a real delimiter."""
    # Rows of blank cells (`;;`) count: the delimiter is the one that makes them rows, and the file is then
    # reported as empty rather than read as a header named ";;".
    widths = [len(cells) for cells in csv.reader(io.StringIO(sample), delimiter=delimiter) if cells]
    if not widths:
        return False, 0, 0
    width, rows = collections.Counter(widths).most_common(1)[0]
    return width > 1, rows, width


def _detect_delimiter(path: pathlib.Path, encoding: str) -> str:
    """The delimiter that splits the first lines into rows of the same width. A tie goes to `;` when the first
    line has one (Excel in a comma-decimal locale), else to a comma; a file none of them splits is a comma's."""
    with path.open(encoding=encoding, newline="") as handle:
        lines = list(itertools.islice((line for line in handle if line.strip()), _SNIFFED_LINES))
    if not lines:
        raise _empty(path)
    sample = "".join(lines)
    order = (";", ",", "\t") if ";" in lines[0] else DELIMITERS
    best = max(order, key=lambda delimiter: _consistency(sample, delimiter))
    return best if _consistency(sample, best)[0] else ","


@dataclasses.dataclass(frozen=True)
class CsvFile:
    path: pathlib.Path
    encoding: str
    delimiter: str
    headers: list[str]

    def _records(self) -> Iterator[tuple[int, list[str]]]:
        """Every row that has something in it (the header too), with the line it ends on."""
        with self.path.open(encoding=self.encoding, newline="") as handle:
            reader = csv.reader(handle, delimiter=self.delimiter)
            for cells in reader:
                if any(cell.strip() for cell in cells):
                    yield reader.line_num, cells

    def rows(self) -> Iterator[tuple[int, list[str]]]:
        """The rows under the header, blank ones skipped, each with the line it ends on."""
        records = self._records()
        next(records)
        return records


def _drop_unused_trailing_headers(file: CsvFile) -> CsvFile:
    """Excel pads every row of `Name;Qty;;` out to the widest one: trailing header cells with no name are
    dropped when nothing sits under them. Anything there keeps them, to be reported as an unnamed column."""
    kept = list(file.headers)
    while kept and not kept[-1].strip():
        kept.pop()
    if len(kept) == len(file.headers) or not kept:
        return file
    if any(cell.strip() for _, cells in file.rows() for cell in cells[len(kept) :]):
        return file
    return dataclasses.replace(file, headers=kept)


def open_csv(path: pathlib.Path) -> CsvFile:
    try:
        encoding = _detect_encoding(path)
        delimiter = _detect_delimiter(path, encoding)
        probe = CsvFile(path, encoding, delimiter, [])
        header = next(probe._records(), None)
        if header is None:
            raise _empty(path)
        return _drop_unused_trailing_headers(dataclasses.replace(probe, headers=header[1]))
    except OSError as exc:
        raise errors.CliError("usage", 2, f"Couldn't read {path}: {exc}") from exc
