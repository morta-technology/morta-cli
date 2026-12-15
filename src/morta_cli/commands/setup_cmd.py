import dataclasses
import textwrap
from typing import Any

import click

from morta_cli import agent_config, agents, catalogue, errors, output, setup_plan
from morta_cli.commands import options
from morta_cli.context import Ctx

_RESTART = {
    "claude-desktop": "Restart Claude Desktop to load it.",
    "codex": "Start a new Codex session to load it.",
}
_NONE_FOUND = (
    "Didn't find Claude Code, Claude Desktop or Codex for this user. Install one and run morta setup again, or "
    "use morta skill install for the skill and morta mcp as the MCP server of any other agent."
)
_FILE_HINT = "Check that the folder and file can be written, then run morta setup again"


@dataclasses.dataclass
class _AgentPlan:
    agent: agents.Agent
    steps: list[setup_plan.Step] = dataclasses.field(default_factory=list)
    status: str = ""
    error: errors.CliError | None = None


def _as_cli_error(exc: Exception) -> errors.CliError:
    """A failure to read or write an agent's files, said plainly, so the other agents carry on."""
    if isinstance(exc, errors.CliError):
        return exc
    if isinstance(exc, UnicodeError):
        return errors.CliError(
            "unexpected",
            1,
            f"Couldn't read a settings file: it isn't UTF-8 text ({exc})",
        )
    if isinstance(exc, OSError):
        where = f" {exc.filename}" if exc.filename else ""
        return errors.CliError(
            "unexpected",
            1,
            f"Couldn't change{where}: {exc.strerror or exc}",
            hint=_FILE_HINT,
        )
    return errors.CliError("unexpected", 1, f"{type(exc).__name__}: {exc}")


def _plan(
    agent: agents.Agent, launcher: agent_config.Launcher, force: bool
) -> _AgentPlan:
    found = _AgentPlan(agent)
    try:
        found.steps = setup_plan.steps(agent, launcher, force=force)
    except (errors.CliError, OSError, UnicodeError) as exc:
        found.error, found.status = _as_cli_error(exc), "failed"
    return found


def _status(steps: list[setup_plan.Step], *, dry_run: bool) -> str:
    if any(step.pending for step in steps):
        return "would set up" if dry_run else "set up"
    if any(step.manual for step in steps):
        return "needs you"
    return "already set up"


def _show(plan: _AgentPlan) -> None:
    click.echo()
    click.echo(click.style(plan.agent.label, bold=True))
    if plan.error is not None:
        _show_error(plan)
        return
    if not any(step.pending or step.manual for step in plan.steps):
        click.echo("  Already set up")
    for step in plan.steps:
        if step.done and not step.note:
            continue
        click.echo(f"  {'+' if step.pending else '-'} {step.action}")
        if step.detail:
            click.echo(textwrap.indent(step.detail, "      "))
        if step.note:
            click.echo(f"    {step.note}")


def _show_error(plan: _AgentPlan) -> None:
    assert plan.error is not None
    made = [step.action for step in plan.steps if step.made]
    for action in made:
        click.echo(f"  Done: {action}")
    click.echo(click.style(f"  Failed: {plan.error.message}", fg="red"))
    if plan.error.hint:
        click.echo(f"  {plan.error.hint}")


def _apply(ctx: Ctx, plan: _AgentPlan) -> None:
    """Make the agent's pending changes once the person agrees."""
    plan.status = _status(plan.steps, dry_run=False)
    if plan.status != "set up":
        return
    if (
        not ctx.agent
        and not ctx.yes
        and not click.confirm(f"Set up {plan.agent.label}?", default=True)
    ):
        plan.status = "skipped"
        return
    try:
        for step in plan.steps:
            if step.pending:
                step.make()
    except (errors.CliError, OSError, UnicodeError) as exc:
        plan.error, plan.status = _as_cli_error(exc), "failed"
        if not ctx.agent:
            _show_error(plan)
        return
    left_to_you = any(step.manual for step in plan.steps)
    plan.status = "needs you" if left_to_you else "set up"
    if not ctx.agent:
        done = (
            "is set up, apart from the step marked - above"
            if left_to_you
            else "is set up"
        )
        click.echo(
            f"{plan.agent.label} {done}. {_RESTART.get(plan.agent.name, '')}".rstrip()
        )


@click.command(
    "setup",
    help="Set up Claude Code, Claude Desktop and Codex to use Morta.\n\n"
    "For each one found on this computer it shows the change first: the Morta skill copied to its skills folder, "
    "and the morta mcp server added to its settings (Claude Code through claude mcp add, Claude Desktop's "
    "claude_desktop_config.json, Codex's config.toml). Settings files keep everything else in them, and a copy "
    "of each is kept first. A morta server set up with a different command is left alone unless you give --force. "
    "In a terminal it asks before each agent; otherwise give --yes, after a look with --dry-run. Running it "
    "again changes nothing.",
)
@options.global_options
@click.option(
    "--force",
    is_flag=True,
    help="Replace a morta server entry or skill copy that differs.",
)
def setup_cmd(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    launcher = agent_config.launcher()
    detected = agents.detect()
    plans = [
        _plan(agent, launcher, kwargs["force"]) for agent in detected if agent.found
    ]
    if (
        not ctx.dry_run
        and ctx.agent
        and not ctx.yes
        and any(s.pending for p in plans for s in p.steps)
    ):
        raise errors.CliError(
            "usage",
            2,
            "morta setup changes your agents' settings",
            hint="See the changes with --dry-run, then re-run with --yes",
        )
    if not ctx.agent:
        click.echo(
            f"Agents will start Morta as: {' '.join([launcher.command, *launcher.args])}"
        )
        if launcher.warning:
            click.echo(click.style(f"Warning: {launcher.warning}", fg="yellow"))
        if not plans:
            click.echo(_NONE_FOUND)
    for plan in plans:
        if not ctx.agent:
            _show(plan)
        if plan.error is not None:
            continue
        if ctx.dry_run:
            plan.status = _status(plan.steps, dry_run=True)
        else:
            _apply(ctx, plan)
    _report(ctx, launcher, detected, plans)
    failed = [plan for plan in plans if plan.error is not None]
    if failed:
        said = "; ".join(f"{plan.agent.label}: {plan.error.message}" for plan in failed if plan.error)
        hints = [plan.error.hint for plan in failed if plan.error and plan.error.hint]
        hint = hints[0] if len(set(hints)) == 1 else "Fix each failure and run morta setup again"
        raise errors.CliError("unexpected", 1, f"Setup didn't finish. {said}", hint=hint)


def _report(
    ctx: Ctx,
    launcher: agent_config.Launcher,
    detected: list[agents.Agent],
    plans: list[_AgentPlan],
) -> None:
    by_name = {plan.agent.name: plan for plan in plans}
    if not ctx.agent:
        missing = [agent.label for agent in detected if not agent.found]
        if plans and missing:
            click.echo(
                click.style(
                    f"Not found on this computer: {', '.join(missing)}", dim=True
                )
            )
        return
    output.render(
        ctx,
        {
            "morta": launcher.entry(),
            "warnings": [launcher.warning] if launcher.warning else [],
            "dryRun": ctx.dry_run,
            "agents": [
                _agent_json(agent, by_name.get(agent.name)) for agent in detected
            ],
        },
    )


def _agent_json(agent: agents.Agent, plan: _AgentPlan | None) -> dict[str, Any]:
    found: dict[str, Any] = {
        "agent": agent.name,
        "label": agent.label,
        "found": agent.found,
        "status": plan.status if plan else "not found",
        "changes": [step.as_json() for step in plan.steps] if plan else [],
    }
    if plan and plan.error is not None:
        found["error"] = output.error_payload(plan.error)["error"]
    return found


catalogue.register("setup", setup_cmd, example="morta setup --yes")
