import pathlib
from typing import Any

import click

from morta_cli import agents, catalogue, errors, output, skill_files
from morta_cli.commands import options
from morta_cli.context import Ctx

_STATUS = {
    skill_files.State.MISSING: "installed",
    skill_files.State.OUTDATED: "updated",
    skill_files.State.CHANGED: "replaced",
    skill_files.State.CURRENT: "already installed",
}


def _target(project: bool, codex: bool) -> pathlib.Path:
    if codex:
        folder = agents.project_agents_skills() if project else agents.agents_skills()
    else:
        folder = (
            pathlib.Path.cwd() / ".claude" / "skills"
            if project
            else agents.claude_home() / "skills"
        )
    return folder / agents.SKILL_NAME


def changed_copy_error(target: pathlib.Path) -> errors.CliError:
    return errors.CliError(
        "usage",
        2,
        f"{target} has been changed since morta installed it, or wasn't installed by morta",
        hint="Re-run with --force to replace it",
    )


@click.group(
    help="Install the skill that teaches Claude Code and Codex to use Morta through this command line."
)
def skill_group() -> None:
    pass


@skill_group.command(
    "install",
    help="Copy the Morta skill to where Claude Code (or Codex) finds it.\n\n"
    "By default it goes to ~/.claude/skills/morta, for every project; --project puts it in ./.claude/skills/morta, "
    "for this project only. With --codex it goes where Codex looks instead: ~/.agents/skills/morta, or "
    "./.agents/skills/morta with --project. A copy changed since it was installed is left alone unless you give "
    "--force. To set up the MCP server as well, run morta setup.",
)
@options.global_options
@click.option(
    "--project",
    is_flag=True,
    help="Install for this folder only, not for every project.",
)
@click.option(
    "--codex",
    is_flag=True,
    help="Install where Codex looks for skills (.agents/skills).",
)
@click.option("--force", is_flag=True, help="Replace a copy that was changed by hand.")
def install(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    target = _target(kwargs["project"], kwargs["codex"])
    found = skill_files.state(target)
    if found is skill_files.State.CHANGED and not kwargs["force"]:
        raise changed_copy_error(target)
    if ctx.dry_run:
        would = "nothing: it is already installed"
        if found is not skill_files.State.CURRENT:
            would = f"write the Morta skill to {target}"
        output.render(ctx, {"would": would})
        return
    if found is not skill_files.State.CURRENT:
        skill_files.install(target)
    _report(ctx, target, _STATUS[found])


def _report(ctx: Ctx, target: pathlib.Path, status: str) -> None:
    if ctx.agent:
        output.render(ctx, {"installed": [str(target)], "status": status})
    else:
        click.echo(f"The Morta skill is {status} in {target}")


catalogue.register("skill install", install, example="morta skill install")
