"""What `morta setup` would change for each agent: the skill copy and the MCP server entry, each shown before it is made."""

import dataclasses
import functools
import json
import pathlib
import shlex
import subprocess
from collections.abc import Callable
from typing import Any

from morta_cli import agent_config, agents, errors, skill_files

_CLAUDE_TIMEOUT = 60
_INSTALL_FLAGS: dict[agents.AgentName, str] = {
    "claude-code": "",
    "claude-desktop": "",
    "codex": " --codex",
}


@dataclasses.dataclass
class Step:
    """One change. `run` is None when the person has to make it themselves; `done` when it is in place, and
    `made` when this run put it there."""

    what: str  # "skill" or "mcp server"
    action: str
    done: bool = False
    run: Callable[[], None] | None = None
    detail: str = ""  # what is written, shown under the action
    note: str = ""
    info: dict[str, Any] = dataclasses.field(default_factory=dict)
    made: bool = False

    @property
    def pending(self) -> bool:
        return not self.done and self.run is not None

    @property
    def manual(self) -> bool:
        return not self.done and self.run is None

    def make(self) -> None:
        if self.run is not None:
            self.run()
            self.done = self.made = True

    def as_json(self) -> dict[str, Any]:
        data = {
            "what": self.what,
            "action": self.action,
            "done": self.done,
            "made": self.made,
            **self.info,
        }
        return {**data, "note": self.note} if self.note else data


def steps(
    agent: agents.Agent, launcher: agent_config.Launcher, *, force: bool
) -> list[Step]:
    """The agent's steps. May raise CliError, OSError or UnicodeError when a settings file can't be read."""
    found = (
        [_skill_step(agent.skill_dir, _INSTALL_FLAGS[agent.name], force)]
        if agent.skill_dir
        else []
    )
    if agent.name == "claude-code":
        found.append(_claude_step(launcher, force=force))
    elif agent.name == "claude-desktop" and agent.mcp_config:
        change = agent_config.desktop_change(agent.mcp_config, launcher, force=force)
        detail = json.dumps(
            {"mcpServers": {agent_config.SERVER: launcher.entry()}}, indent=2
        )
        found.append(_file_step(change, detail, launcher))
    elif agent.name == "codex" and agent.mcp_config:
        change = agent_config.codex_change(agent.mcp_config, launcher, force=force)
        found.append(
            _file_step(change, agent_config.toml_snippet(launcher).strip(), launcher)
        )
    return found


def _skill_step(target: pathlib.Path, install_flags: str, force: bool) -> Step:
    found = skill_files.state(target)
    info = {"path": str(target)}
    install = Step("skill", "", run=lambda: skill_files.install(target), info=info)
    if found is skill_files.State.CURRENT:
        return Step("skill", f"The Morta skill is in {target}", done=True, info=info)
    if found is skill_files.State.CHANGED and not force:
        note = f"It was changed by hand, so it is left as it is; morta setup --force (or morta skill install{install_flags} --force) replaces it"
        return Step(
            "skill",
            f"Leave the Morta skill in {target}",
            done=True,
            note=note,
            info=info,
        )
    verbs = {
        skill_files.State.MISSING: "Copy the Morta skill to",
        skill_files.State.OUTDATED: "Update the Morta skill in",
    }
    install.action = (
        f"{verbs.get(found, 'Replace the hand-changed Morta skill in')} {target}"
    )
    return install


def _claude_words(launcher: agent_config.Launcher) -> list[str]:
    return [
        "mcp",
        "add",
        "--scope",
        "user",
        agent_config.SERVER,
        "--",
        launcher.command,
        *launcher.args,
    ]


_REMOVE_WORDS = ["mcp", "remove", "--scope", "user", agent_config.SERVER]


def _claude_step(launcher: agent_config.Launcher, *, force: bool) -> Step:
    words = _claude_words(launcher)
    shown = shlex.join(["claude", *words])
    info: dict[str, Any] = {"command": shown}
    binary = agents.claude_binary()
    if binary is None:
        return Step("mcp server", f"Run {shown} once claude is on your PATH", info=info)
    try:
        current = _registered(binary)
    except errors.CliError as exc:
        # Neither "registered" nor "not registered": adding one now could replace a different entry unasked.
        return Step(
            "mcp server",
            "Leave Claude Code as it is: couldn't tell whether it has a morta server",
            run=functools.partial(_raise, exc),
            info=info,
        )
    if current is None:
        return Step(
            "mcp server",
            f"Run {shown}",
            run=lambda: _run_claude(binary, words),
            info=info,
        )
    wanted = " ".join([launcher.command, *launcher.args])
    if current:
        info["current"] = current
    if current == wanted or not (current or force):
        return Step(
            "mcp server",
            "The morta server is registered with Claude Code",
            done=True,
            info=info,
        )
    if not force:
        note = (
            f"morta is already set up in Claude Code with a different command: {current}; "
            "run morta setup --force to replace it"
        )
        return Step(
            "mcp server",
            "Leave the morta server in Claude Code as it is",
            done=True,
            note=note,
            info=info,
        )
    removal = shlex.join(["claude", *_REMOVE_WORDS])
    was = f" (currently: {current})" if current else ""
    return Step(
        "mcp server",
        f"Replace the morta server in Claude Code{was}: run {removal}, then {shown}",
        run=lambda: _replace_in_claude(binary, words),
        info=info,
    )


# What `claude mcp get` says, exiting 1, for a name it doesn't have: "No MCP server found with name: morta" in
# older Claude Code, 'No MCP server named "morta". Configured servers: …' in newer (2.1.348 does).
_NOT_REGISTERED = ("no mcp server found", f'no mcp server named "{agent_config.SERVER}"')


def _registered(binary: str) -> str | None:
    """How Claude Code starts the morta server, its command and arguments joined by spaces as `claude mcp get`
    shows them; "" when it is registered but the output doesn't say how, and None when it isn't registered.
    Raises CliError when `claude mcp get` fails in any other way, as it can't say which."""
    try:
        found = subprocess.run(
            [binary, "mcp", "get", agent_config.SERVER],
            capture_output=True,
            text=True,
            timeout=_CLAUDE_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _unknown(f"Couldn't run claude: {exc}") from exc
    if found.returncode != 0:
        said = (found.stderr + found.stdout).strip()
        if any(phrase in said.lower() for phrase in _NOT_REGISTERED):
            return None
        raise _unknown(f"claude mcp get failed: {said or f'exit code {found.returncode}'}")
    fields: dict[str, str] = {}
    for line in found.stdout.splitlines():
        name, colon, value = line.strip().partition(":")
        if colon:
            fields.setdefault(name.strip().lower(), value.strip())
    command = fields.get("command", "")
    return " ".join(part for part in (command, fields.get("args", "")) if part) if command else ""


def _unknown(message: str) -> errors.CliError:
    return errors.CliError(
        "unexpected",
        1,
        f"{message}; so the morta server in Claude Code, if any, was left as it is",
        hint=f"Run morta setup again, or check with: claude mcp get {agent_config.SERVER}",
    )


def _raise(exc: errors.CliError) -> None:
    raise exc


def _replace_in_claude(binary: str, words: list[str]) -> None:
    _run_claude(binary, _REMOVE_WORDS)
    try:
        _run_claude(binary, words)
    except errors.CliError as exc:
        raise errors.CliError(
            exc.code,
            exc.exit_code,
            f"{exc} (the old morta entry was removed, so Claude Code has none now)",
            hint=f"Run morta setup again, or: claude {shlex.join(words)}",
        ) from exc


def _run_claude(binary: str, words: list[str]) -> None:
    try:
        done = subprocess.run(
            [binary, *words], capture_output=True, text=True, timeout=_CLAUDE_TIMEOUT
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise errors.CliError("unexpected", 1, f"Couldn't run claude: {exc}") from exc
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip() or f"exit code {done.returncode}"
        raise errors.CliError(
            "unexpected", 1, f"claude {' '.join(words[:2])} failed: {said}"
        )


def _file_step(
    change: agent_config.EntryChange, detail: str, launcher: agent_config.Launcher
) -> Step:
    path = change.path
    info: dict[str, Any] = {"file": str(path), "entry": launcher.entry()}
    if change.current is not None:
        info["current"] = change.current
    edit = change.edit
    if edit is None:
        if change.presence == "same":
            return Step(
                "mcp server", f"The morta server is in {path}", done=True, info=info
            )
        note = (
            f"morta is already set up in {path} with a different command: {change.current}; "
            "run morta setup --force to replace it"
        )
        return Step(
            "mcp server",
            f"Leave the morta server in {path} as it is",
            done=True,
            note=note,
            info=info,
        )
    info["losesComments"] = edit.loses_comments
    if edit.backup is not None:
        info["backup"] = str(edit.backup)
    backup = (
        f" (the file as it is now is copied to {edit.backup.name})"
        if edit.backup
        else ""
    )
    if change.presence == "different":
        action = (
            f"Replace the morta server in {path} (currently: {change.current}){backup}"
        )
    else:
        action = f"Add the morta server to {path}{backup}"
    note = (
        f"{path.name} has to be written out afresh, so the comments in it will be lost"
        if edit.loses_comments
        else ""
    )
    return Step(
        "mcp server", action, run=edit.apply, detail=detail, note=note, info=info
    )
