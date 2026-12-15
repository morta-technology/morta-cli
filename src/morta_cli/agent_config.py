"""The `morta mcp` entry in Claude Desktop's JSON and Codex's TOML settings, merged in without disturbing the rest,
and the command agents start it with."""

import dataclasses
import json
import pathlib
import shlex
import shutil
import sys
import tempfile
from typing import Any, Literal

import tomli_w

from morta_cli import config_files

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

SERVER = "morta"
_UNSTABLE_PARTS = frozenset(
    {".venv", "venv", ".tox", "build", ".cache", "Caches", "site-packages"}
)


@dataclasses.dataclass(frozen=True)
class Launcher:
    """How an agent starts `morta mcp`: the command and its arguments, and a warning when that may not last."""

    command: str
    args: list[str]
    warning: str | None = None

    def entry(self) -> dict[str, Any]:
        return {"command": self.command, "args": list(self.args)}


def temporary_folder() -> pathlib.Path:
    return pathlib.Path(tempfile.gettempdir())


def unstable(path: pathlib.Path) -> bool:
    """A path in a temporary folder, a virtualenv, or a build or cache folder (uvx and pipx run from caches)."""
    in_temporary = path.resolve().is_relative_to(temporary_folder().resolve())
    return in_temporary or any(
        part in _UNSTABLE_PARTS or part.startswith("archive-v") for part in path.parts
    )


def launcher() -> Launcher:
    """The running `morta` by its absolute path: the one on PATH, else the script this process was started as.
    Run as a module, it is the module through this Python."""
    on_path = shutil.which("morta")
    started_as = pathlib.Path(sys.argv[0]) if sys.argv and sys.argv[0] else None
    if on_path:
        found = pathlib.Path(on_path).absolute()
    elif started_as and started_as.stem == "morta" and started_as.exists():
        found = started_as.resolve()
    else:
        command = pathlib.Path(sys.executable)
        return Launcher(
            str(command),
            ["-m", "morta_cli", "mcp"],
            _warning(command, run_as_module=True),
        )
    return Launcher(str(found), ["mcp"], _warning(found, run_as_module=False))


def _warning(path: pathlib.Path, *, run_as_module: bool) -> str | None:
    if run_as_module:
        return (
            f"morta isn't on your PATH, so agents will start it as {path} -m morta_cli. "
            "Install morta (pipx install morta-cli) and run setup again so that lasts."
        )
    if unstable(path):
        return (
            f"{path} looks like a temporary or development copy of morta; if it goes, agents can't start Morta. "
            "Install morta (pipx install morta-cli) and run setup again."
        )
    return None


Presence = Literal["missing", "same", "different"]


@dataclasses.dataclass(frozen=True)
class EntryChange:
    """What a settings file holds for morta, as `current` describes it, and the edit to make, if any."""

    path: pathlib.Path
    presence: Presence
    current: str | None
    edit: config_files.FileEdit | None


def describe(entry: Any) -> str:
    """An MCP server entry as a person reads it: its command line, or its URL."""
    if isinstance(entry, dict) and isinstance(entry.get("command"), str):
        args = entry.get("args") if isinstance(entry.get("args"), list) else []
        return shlex.join([entry["command"], *(str(arg) for arg in args)])
    if isinstance(entry, dict) and entry.get("url"):
        return str(entry["url"])
    return json.dumps(entry)


def _presence(existing: Any, launcher: Launcher) -> Presence:
    if existing is None:
        return "missing"
    wanted = launcher.entry()
    if isinstance(existing, dict) and all(existing.get(key) == value for key, value in wanted.items()):
        return "same"
    return "different"


def _found(path: pathlib.Path, existing: Any, launcher: Launcher) -> EntryChange:
    """What the file holds for morta, with no edit yet."""
    current = describe(existing) if existing is not None else None
    return EntryChange(path, _presence(existing, launcher), current, None)


def _left_as_is(found: EntryChange, *, force: bool) -> bool:
    """Whether nothing is to change: the entry is already right, or it differs and isn't to be replaced."""
    return found.presence == "same" or (found.presence == "different" and not force)


def desktop_change(path: pathlib.Path, launcher: Launcher, *, force: bool) -> EntryChange:
    """Adding `morta mcp` to Claude Desktop's settings; an entry that differs is replaced only with `force`."""
    before = config_files.read(path)
    try:
        settings = json.loads(before.text) if before and before.text.strip() else {}
    except ValueError as exc:
        raise config_files.unreadable(path, f"it isn't valid JSON ({exc})") from exc
    if not isinstance(settings, dict) or not isinstance(settings.get("mcpServers", {}), dict):
        raise config_files.unreadable(path, "it isn't the settings object Claude Desktop writes")
    servers = settings.setdefault("mcpServers", {})
    found = _found(path, servers.get(SERVER), launcher)
    if _left_as_is(found, force=force):
        return found
    servers[SERVER] = launcher.entry()
    after = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
    return dataclasses.replace(found, edit=config_files.FileEdit.of(path, before, after))


def toml_snippet(launcher: Launcher) -> str:
    return tomli_w.dumps({"mcp_servers": {SERVER: launcher.entry()}})


def codex_change(path: pathlib.Path, launcher: Launcher, *, force: bool) -> EntryChange:
    """Adding `[mcp_servers.morta]` to Codex's config.toml; an entry that differs is replaced only with `force`.

    A new table is added to the end of the file as text, which keeps its comments and layout; replacing an
    entry needs the file written out afresh, which loses its comments."""
    before = config_files.read(path)
    text = before.text if before else ""
    try:
        config = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise config_files.unreadable(path, f"it isn't valid TOML ({exc})") from exc
    servers = config.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise config_files.unreadable(path, "its mcp_servers isn't a table")
    found = _found(path, servers.get(SERVER), launcher)
    if _left_as_is(found, force=force):
        return found
    wanted = {**config, "mcp_servers": {**servers, SERVER: launcher.entry()}}
    if found.presence == "missing":
        appended = _append(text, toml_snippet(launcher))
        if _parses_to(appended, wanted):
            return dataclasses.replace(found, edit=config_files.FileEdit.of(path, before, appended))
    edit = config_files.FileEdit.of(path, before, tomli_w.dumps(wanted), loses_comments="#" in text)
    return dataclasses.replace(found, edit=edit)


def _append(text: str, snippet: str) -> str:
    if text and not text.endswith("\n"):
        text += "\n"
    return text + ("\n" if text.strip() else "") + snippet


def _parses_to(text: str, wanted: dict[str, Any]) -> bool:
    """Whether appending worked: it can't when, say, mcp_servers is written as an inline table."""
    try:
        return tomllib.loads(text) == wanted
    except tomllib.TOMLDecodeError:
        return False
