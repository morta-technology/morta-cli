"""The agent skill shipped in the package, and copying it to where Claude Code and Codex look for skills.

A copy carries a stamp of what was written, so a later version can replace an untouched copy but never one
somebody edited.
"""

import enum
import hashlib
import json
import pathlib

from morta_cli import config_files, errors

SOURCE = pathlib.Path(__file__).parent / "skill"
STAMP = ".morta-skill.json"


class State(enum.Enum):
    MISSING = "missing"
    CURRENT = "current"  # the same as the package's
    OUTDATED = "outdated"  # an earlier version, as it was installed
    CHANGED = "changed"  # edited since it was installed, or not installed by morta


def package_files() -> dict[str, bytes]:
    """The skill's files by their path inside it, e.g. `reference/workflows.md`."""
    return _read_tree(SOURCE)


def _read_tree(root: pathlib.Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and path.name != STAMP and "__pycache__" not in path.parts
    }


def _digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _stamp(target: pathlib.Path) -> dict[str, str] | None:
    try:
        recorded = json.loads((target / STAMP).read_text("utf-8"))["files"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return recorded if isinstance(recorded, dict) else None


def _replace(path: pathlib.Path, content: bytes) -> None:
    """Write `path` so an existing file, or a symlink, is replaced, never written through: a link in the skill's
    folder can't make an install overwrite a file outside it."""
    config_files.replace_file(path, content, 0o644)


def write_stamp(target: pathlib.Path, files: dict[str, bytes]) -> None:
    stamp = {"files": {name: _digest(content) for name, content in files.items()}}
    _replace(target / STAMP, (json.dumps(stamp, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def state(target: pathlib.Path) -> State:
    if not (target / "SKILL.md").exists():
        return State.MISSING
    wanted = package_files()
    if all(_same(target / name, content) for name, content in wanted.items()):
        return State.CURRENT
    recorded = _stamp(target)
    if recorded and all(
        _digest_of(target / name) == digest for name, digest in recorded.items()
    ):
        return State.OUTDATED
    return State.CHANGED


def _same(path: pathlib.Path, content: bytes) -> bool:
    return path.is_file() and path.read_bytes() == content


def _digest_of(path: pathlib.Path) -> str | None:
    return _digest(path.read_bytes()) if path.is_file() else None


def _within(target: pathlib.Path, name: str) -> bool:
    """Whether `name` is a path inside `target` reached through real folders: not absolute, no `..`, and no folder on
    the way a symlink, which could lead outside it. The file itself may be a link: it is replaced, not followed."""
    relative = pathlib.PurePosixPath(name)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        return False
    if "\\" in name or pathlib.PureWindowsPath(name).anchor:  # Windows reads `\` as a separator, `C:` as a drive
        return False
    folder = target
    for part in relative.parts[:-1]:
        folder = folder / part
        if folder.is_symlink():
            return False
    return True


def install(target: pathlib.Path) -> None:
    """Write the package's skill to `target`, removing files an earlier version wrote that this one doesn't have.

    Nothing is written or removed through a link at `target` or inside it: one there points at something other than
    this skill. Folders above `target` are followed as they are: a linked `~/.claude` or `~/.claude/skills` is where
    that person keeps their skills (a dotfiles repository, say), so the skill belongs there."""
    if target.is_symlink():
        raise errors.CliError(
            "unexpected",
            1,
            f"{target} is a link to somewhere else, so the skill wasn't copied there",
            hint=f"Remove the link, then run the command again: rm {target}",
        )
    wanted = package_files()
    for name in set(_stamp(target) or {}) - set(wanted):
        if _within(target, name):  # the stamp is a file anyone can edit
            (target / name).unlink(missing_ok=True)
    for name, content in wanted.items():
        path = target / name
        if not _within(target, name):
            raise errors.CliError(
                "unexpected",
                1,
                f"{path.parent} is a link to somewhere else, so the skill wasn't copied there",
                hint=f"Remove the link, then run the command again: rm {path.parent}",
            )
        path.parent.mkdir(parents=True, exist_ok=True)
        _replace(path, content)
    write_stamp(target, wanted)
