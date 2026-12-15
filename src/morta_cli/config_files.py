"""Reading and rewriting another program's settings file without spoiling it.

The text is kept as the program wrote it: a byte-order mark and Windows line endings come back as they were, a
symlink's target is the file changed (a link to nothing is refused), the old file is copied aside first (never over an earlier copy), its
permissions are kept, and a read-only file is refused rather than replaced.
"""

import codecs
import dataclasses
import datetime
import os
import pathlib
import shutil
import tempfile

from morta_cli import errors

_PRIVATE = 0o600


@dataclasses.dataclass(frozen=True)
class Source:
    """A file's text with its line endings made `\\n`, and how to write it back the same way."""

    text: str
    bom: bool = False
    crlf: bool = False


def unreadable(path: pathlib.Path, problem: str) -> errors.CliError:
    return errors.CliError(
        "unexpected",
        1,
        f"Couldn't read {path}: {problem}",
        hint="Fix the file, or add the morta server to it by hand; nothing was changed",
    )


def read(path: pathlib.Path) -> Source | None:
    """The file's text, or None when there is no file."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if path.is_symlink():  # a link to nothing: writing would make a file wherever it points
            raise unreadable(path, f"it links to {os.readlink(path)}, which doesn't exist") from None
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise unreadable(path, "it isn't UTF-8 text") from exc
    return Source(
        text.replace("\r\n", "\n"),
        bom=raw.startswith(codecs.BOM_UTF8),
        crlf="\r\n" in text,
    )


def _taken(path: pathlib.Path) -> bool:
    """Whether something is at `path`: a link counts even when what it points at is gone, as a copy would follow it."""
    return path.exists() or path.is_symlink()


def backup_path(path: pathlib.Path) -> pathlib.Path:
    """Where the file as it is now is copied: `<name>.bak`, or a dated name when a `.bak` is already there."""
    bak = path.with_name(f"{path.name}.bak")
    if not _taken(bak):
        return bak
    stamp = f"{path.name}.morta-backup-{datetime.datetime.now():%Y%m%d-%H%M%S}"
    candidate = path.with_name(stamp)
    number = 1
    while _taken(candidate):  # two runs in the same second: never overwrite the earlier copy
        number += 1
        candidate = path.with_name(f"{stamp}-{number}")
    return candidate


def check_writable(path: pathlib.Path) -> None:
    target = path.resolve()
    if target.exists() and not os.access(target, os.W_OK):
        raise errors.CliError(
            "unexpected",
            1,
            f"{target} is read-only, so it was left as it is",
            hint="Make it writable and run morta setup again, or add the morta server to it by hand",
        )


@dataclasses.dataclass(frozen=True)
class FileEdit:
    """A settings file as it is and as it will be. `loses_comments` when it has to be written out afresh."""

    path: pathlib.Path
    before: Source | None
    after: str
    loses_comments: bool = False
    backup: pathlib.Path | None = None

    @staticmethod
    def of(
        path: pathlib.Path,
        before: Source | None,
        after: str,
        *,
        loses_comments: bool = False,
    ) -> "FileEdit":
        check_writable(path)
        backup = backup_path(path.resolve()) if before is not None else None
        return FileEdit(path, before, after, loses_comments, backup)

    def apply(self) -> None:
        bom = self.before is not None and self.before.bom
        crlf = self.before is not None and self.before.crlf
        write(self.path, self.after, bom=bom, crlf=crlf, backup=self.backup)


def _copy_to_new_file(source: pathlib.Path, backup: pathlib.Path) -> None:
    """Copy `source` to `backup`, which must not exist yet: opened exclusively, so the copy never goes through a link
    or over a file that appeared there since the name was chosen. Then a fresh name is taken instead."""
    try:
        stream = backup.open("xb")
    except FileExistsError:
        backup = backup_path(source)
        stream = backup.open("xb")
    with stream, source.open("rb") as original:
        shutil.copyfileobj(original, stream)
    shutil.copystat(source, backup)


def write(
    path: pathlib.Path,
    text: str,
    *,
    bom: bool = False,
    crlf: bool = False,
    backup: pathlib.Path | None = None,
) -> None:
    """Write `text` (with `\\n` line endings) to `path` through a temporary file beside it. An existing file is
    copied to `backup` (default `backup_path`) first and keeps its permissions; a new one is readable by its owner
    only, as these files can hold secrets."""
    target = path.resolve()
    check_writable(target)
    if target.exists():
        _copy_to_new_file(target, backup or backup_path(target))
        mode = target.stat().st_mode & 0o7777
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = _PRIVATE
    data = (text.replace("\n", "\r\n") if crlf else text).encode("utf-8")
    replace_file(target, codecs.BOM_UTF8 + data if bom else data, mode)


def replace_file(path: pathlib.Path, content: bytes, mode: int | None = None) -> None:
    """Put `content` at `path` through a temporary file `mkstemp` makes new beside it (owner-only, under a random
    name), then renamed over it: an existing file, or a link, is replaced, never written through, and nothing already
    in the folder is written into. `mode` sets the file's permissions; without it the file is its owner's only."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        if mode is not None:
            os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        pathlib.Path(temporary).unlink(missing_ok=True)
        raise
