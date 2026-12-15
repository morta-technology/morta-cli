import os
import sys
import traceback
from typing import Any, NoReturn

import click

from morta_cli import __version__, config, context, errors, output
from morta_cli.commands import (
    auth,
    catalogue_cmd,
    config_cmd,
    export_cmd,
    generated,
    import_cmd,
    mcp_cmd,
    open_cmd,
    setup_cmd,
    skill_cmd,
    update_cmd,
)
from morta_cli.mascot import art, welcome

_MANIFEST_NOTE_KEY = "morta.manifest_note"
_REPORT_HINT = "Please report this to support@morta.io; set MORTA_DEBUG=1 for a traceback"


def _agent_for(ctx: click.Context | None) -> bool:
    root = ctx.find_root() if ctx is not None else None
    if root is not None and root.meta.get(context.AGENT_META_KEY) is not None:
        return bool(root.meta[context.AGENT_META_KEY])
    parsed_so_far = root.params.get("output") if root is not None else None
    return context.detect_agent(context.stdout_isatty(), parsed_so_far, os.environ)


def _silence_stdout() -> None:
    """Point stdout at /dev/null so the flush at interpreter exit can't raise BrokenPipeError."""
    try:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (OSError, ValueError):
        pass


def _mascot_for(ctx: click.Context | None, agent: bool) -> bool:
    """Whether Mort may appear beside an error: the command's Ctx says, or the environment when there is none."""
    if ctx is None:
        return False
    found = ctx.meta.get(context.LEAF_CTX_META_KEY) or ctx.find_root().obj
    if isinstance(found, context.Ctx):
        return found.mascot
    quiet = bool(ctx.find_root().params.get("quiet"))
    return not (agent or quiet or os.environ.get("MORTA_NO_MASCOT"))


def _unexpected(exc: Exception) -> errors.CliError:
    if os.environ.get("MORTA_DEBUG"):
        traceback.print_exception(exc)
    return errors.CliError("unexpected", 1, f"Unexpected error: {type(exc).__name__}: {exc}", hint=_REPORT_HINT)


def _from_click(exc: click.ClickException) -> errors.CliError:
    if isinstance(exc, click.UsageError):
        hint = f'Run "{exc.ctx.command_path} --help" for usage' if exc.ctx else None
        return errors.CliError("usage", exc.exit_code, exc.format_message(), hint=hint)
    return errors.CliError("unexpected", exc.exit_code, exc.format_message())


def _finish(code: int) -> NoReturn:
    """Exit with `code` after flushing stdout here, where a closed pipe is still handled quietly."""
    try:
        sys.stdout.flush()
    except BrokenPipeError:
        _silence_stdout()
    sys.exit(code)


def _exit(agent: bool, err: errors.CliError, *, mascot: bool = False) -> NoReturn:
    output.emit_error(agent, err, show_mort=mascot)
    _finish(err.exit_code)


def _use_utf8() -> None:
    """Data is Unicode whatever the terminal's codec: a cp1252 stdout must not crash on a Polish hub name."""
    for stream in (sys.stdout, sys.stderr):
        art.remember_encoding(stream)
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if encoding != "utf8" and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


class MortaGroup(click.Group):
    """The root group: turns every failure of any subcommand into a clean message and exit code.

    Commands registered on it by hand win; the rest come from the generated tree, built on first use.
    """

    def _generated(self, ctx: click.Context) -> click.Group | None:
        group = generated.root()
        if group is None and not ctx.meta.get(_MANIFEST_NOTE_KEY):
            ctx.meta[_MANIFEST_NOTE_KEY] = True
            output.emit_note(_agent_for(ctx), bool(ctx.params.get("quiet")), generated.MISSING_MANIFEST_NOTE)
        return group

    def list_commands(self, ctx: click.Context) -> list[str]:
        group = self._generated(ctx)
        return sorted({*super().list_commands(ctx), *(group.list_commands(ctx) if group else ())})

    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        by_hand = super().get_command(ctx, cmd_name)
        if by_hand is not None:
            return by_hand
        group = self._generated(ctx)
        return group.get_command(ctx, cmd_name) if group else None

    def invoke(self, ctx: click.Context) -> None:
        try:
            super().invoke(ctx)  # a command's return value is never an exit code
            sys.stdout.flush()
        except (click.ClickException, click.exceptions.Exit):
            raise
        except (KeyboardInterrupt, click.Abort):
            sys.exit(130)
        except BrokenPipeError:
            _silence_stdout()
            sys.exit(0)
        except errors.CliError as err:
            agent = _agent_for(ctx)
            _exit(agent, err, mascot=_mascot_for(ctx, agent))
        except Exception as exc:
            agent = _agent_for(ctx)
            _exit(agent, _unexpected(exc), mascot=_mascot_for(ctx, agent))

    def main(self, *args: Any, **kwargs: Any) -> NoReturn:
        kwargs.pop("standalone_mode", None)
        _use_utf8()
        try:
            result = super().main(*args, standalone_mode=False, **kwargs)
        except click.ClickException as exc:
            if _agent_for(exc.ctx if isinstance(exc, click.UsageError) else None):
                _exit(True, _from_click(exc))
            exc.show()
            _finish(exc.exit_code)
        except (KeyboardInterrupt, click.Abort):
            sys.exit(130)
        # invoke() returns nothing, so an int here is the code of a click Exit (--help, --version, ctx.exit)
        _finish(result if isinstance(result, int) else 0)


@click.group(
    cls=MortaGroup,
    invoke_without_command=True,
    help="Command line interface for the Morta API.",
)
@click.option("--profile", help="Profile to use (default: MORTA_PROFILE or 'default').")
@click.option("--region", type=context.RegionType(), help="Region to talk to; overrides the profile.")
@click.option("--api-key", help="API key to use instead of MORTA_API_KEY or the saved key.")
@click.option(
    "--output", "-o", type=click.Choice(context.OUTPUT_MODES), help="Output format (default: table, or json when piped)."
)
@click.option("--fields", help="Comma-separated fields to show, e.g. name,owner.name.")
@click.option("--quiet", "-q", is_flag=True, help="Suppress progress and status messages.")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompts.")
@click.option("--dry-run", is_flag=True, help="Show the request that would be sent, without sending it.")
@click.version_option(__version__, message="morta-cli %(version)s")
@click.pass_context
def cli(
    ctx: click.Context,
    profile: str | None,
    region: str | None,
    api_key: str | None,
    output: str | None,
    fields: str | None,
    quiet: bool,
    yes: bool,
    dry_run: bool,
) -> None:
    agent = context.detect_agent(context.stdout_isatty(), output, os.environ)
    ctx.meta[context.AGENT_META_KEY] = agent
    if ctx.invoked_subcommand is None and agent:
        click.echo(ctx.get_help())
        return
    ctx.obj = context.build_ctx(
        agent=agent,
        profile_name=profile,
        region=region,
        api_key=api_key,
        output=output,
        fields=fields,
        quiet=quiet,
        yes=yes,
        dry_run=dry_run,
    )
    if ctx.invoked_subcommand is None:
        welcome.show(ctx.obj)


for _command in (
    auth.login,
    auth.logout,
    auth.whoami,
    open_cmd.open_cmd,
    export_cmd.export_cmd,
    import_cmd.import_cmd,
    catalogue_cmd.commands_cmd,
    catalogue_cmd.describe_cmd,
    mcp_cmd.mcp_cmd,
    setup_cmd.setup_cmd,
    update_cmd.update_cmd,
):
    cli.add_command(_command)
cli.add_command(config_cmd.config_group, "config")
cli.add_command(skill_cmd.skill_group, "skill")


def main() -> NoReturn:
    update_cmd.remove_stale_old_copy()
    cli.main(prog_name="morta")
