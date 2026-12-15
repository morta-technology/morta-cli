"""The AI agents on this computer that `morta setup` can wire up, and where each keeps its skills and MCP servers."""

import dataclasses
import os
import pathlib
import shutil
import sys
from typing import Literal

AgentName = Literal["claude-code", "claude-desktop", "codex"]
LABELS: dict[AgentName, str] = {
    "claude-code": "Claude Code",
    "claude-desktop": "Claude Desktop",
    "codex": "Codex",
}
SKILL_NAME = "morta"
_DESKTOP_CONFIG = "claude_desktop_config.json"


@dataclasses.dataclass(frozen=True)
class Agent:
    name: AgentName
    found: bool
    skill_dir: pathlib.Path | None
    mcp_config: pathlib.Path | None

    @property
    def label(self) -> str:
        return LABELS[self.name]


def claude_binary() -> str | None:
    """The `claude` command, if it is on PATH."""
    return shutil.which("claude")


def codex_binary() -> str | None:
    """The `codex` command, if it is on PATH."""
    return shutil.which("codex")


def claude_home() -> pathlib.Path:
    return pathlib.Path.home() / ".claude"


def codex_home() -> pathlib.Path:
    """Codex's folder: CODEX_HOME when set, as Codex itself reads it, else ~/.codex."""
    configured = os.environ.get("CODEX_HOME")
    return pathlib.Path(configured) if configured else pathlib.Path.home() / ".codex"


def agents_skills() -> pathlib.Path:
    """Where Codex looks for a user's skills (https://developers.openai.com/codex/skills): ~/.agents/skills.
    It still reads $CODEX_HOME/skills, but only for compatibility."""
    return pathlib.Path.home() / ".agents" / "skills"


def project_agents_skills() -> pathlib.Path:
    """Where Codex looks for a project's skills: .agents/skills, from the folder it starts in up to the repository's."""
    return pathlib.Path.cwd() / ".agents" / "skills"


def desktop_config_path(platform: str | None = None) -> pathlib.Path:
    """Where Claude Desktop keeps its settings, MCP servers included."""
    platform = platform or sys.platform
    home = pathlib.Path.home()
    if platform == "darwin":
        return home / "Library" / "Application Support" / "Claude" / _DESKTOP_CONFIG
    if platform == "win32":
        appdata = os.environ.get("APPDATA")
        return (
            (pathlib.Path(appdata) if appdata else home / "AppData" / "Roaming")
            / "Claude"
            / _DESKTOP_CONFIG
        )
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (pathlib.Path(xdg) if xdg else home / ".config") / "Claude" / _DESKTOP_CONFIG


def detect() -> list[Agent]:
    """Claude Code, Claude Desktop and Codex, each marked found when it looks installed for this user."""
    desktop = desktop_config_path()
    codex = codex_home()
    return [
        Agent(
            "claude-code",
            found=claude_binary() is not None or claude_home().is_dir(),
            skill_dir=claude_home() / "skills" / SKILL_NAME,
            mcp_config=None,  # registered through `claude mcp add`, which owns that file
        ),
        # The app makes its folder on first start and the file once a setting is saved.
        Agent(
            "claude-desktop",
            found=desktop.parent.is_dir(),
            skill_dir=None,
            mcp_config=desktop,
        ),
        Agent(
            "codex",
            found=codex.is_dir() or codex_binary() is not None,
            skill_dir=agents_skills() / SKILL_NAME,
            mcp_config=codex / "config.toml",
        ),
    ]
