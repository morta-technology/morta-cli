from typing import Any

import click

from morta_cli import catalogue, output
from morta_cli.commands import options


@click.command(
    name="mcp",
    help="Run a local MCP server so Claude Desktop, Claude Code or Codex can use Morta.\n\n"
    "It speaks MCP over stdin and stdout and signs in as `morta` does (your saved key, or MORTA_API_KEY), so "
    "run `morta login` first. Add it to Claude Code with `claude mcp add morta -- morta mcp`. It gives the "
    "assistant tools to list your Hubs, read and write table rows and open Morta links, plus find_command and "
    "run_command to reach every other command.",
)
@options.global_options
def mcp_cmd(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    if ctx.dry_run:
        output.render(ctx, {"would": "run the MCP server over stdin and stdout"})
        return
    from morta_cli import mcp_server  # imported here: the MCP SDK is slow to load, and only this command needs it

    mcp_server.build_server(ctx).run()


catalogue.register("mcp", mcp_cmd, example="morta mcp")
