import dataclasses
import json
from typing import Any

import click
from rich.table import Table
from rich.text import Text

from morta_cli import catalogue, errors, output
from morta_cli.commands import generated, options
from morta_cli.context import Ctx
from morta_cli.manifest import Manifest

_GENERAL = "general"
_SEARCH_HINT = 'Run "morta commands --search <words>" to find a command'
_JSON_HELP = "Print JSON even in a terminal."


def _ctx(kwargs: dict[str, Any]) -> Ctx:
    ctx = options.resolve_ctx(kwargs)
    return dataclasses.replace(ctx, output="json") if kwargs["as_json"] else ctx


def _group(command: str) -> str:
    words = command.split()
    return words[1] if len(words) > 2 else _GENERAL


def _print_table(ctx: Ctx, found: list[dict[str, Any]], *, grouped: bool) -> None:
    console = output.stdout_console(ctx)
    if not found:
        output.note(ctx, "No commands match")
        return
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in found:
        groups.setdefault(_group(item["command"]) if grouped else "", []).append(item)
    for name, items in groups.items():
        if name:
            console.print(Text(name, style="bold"))
        table = Table(box=None, show_header=False, pad_edge=False)
        for item in items:
            table.add_row(Text(item["command"]), Text(item.get("summary", ""), style="dim"))
        console.print(table)


@click.command(
    name="commands",
    help="List every command with what it does, for people and AI agents.\n\n"
    "In a terminal this is a table grouped by area; piped, or with --json, it is a JSON array giving each command's "
    "summary and an example, short enough to read whole (--full adds arguments, options and request bodies; "
    "morta describe shows one command in full). Use --search to find a command by what you want to do.",
)
@options.global_options
@click.option("--json", "as_json", is_flag=True, help=_JSON_HELP)
@click.option("--search", "query", metavar="Q", help="Show only the best matches for these words, e.g. 'add rows'.")
@click.option("--full", is_flag=True, help="In JSON, give each command's complete entry, as morta describe does.")
def commands_cmd(**kwargs: Any) -> None:
    ctx = _ctx(kwargs)
    manifest = generated.manifest()
    query = kwargs["query"]
    found = catalogue.search(manifest, query) if query else catalogue.entries(manifest)
    if ctx.output == "table":
        _print_table(ctx, found, grouped=not query)
    else:
        output.render(ctx, found if kwargs["full"] else [catalogue.summarise(item) for item in found])


def unknown_command(manifest: Manifest, words: list[str]) -> errors.CliError:
    close = catalogue.closest(manifest, words)
    message = f"There is no command {catalogue.command_name(words)}"
    if close:
        message += f". Did you mean {', '.join(close)}?"
    return errors.CliError("usage", 2, message, hint=_SEARCH_HINT)


def _print_group(item: dict[str, Any]) -> None:
    click.echo(f"{item['command']} (command group)")
    if item.get("groups"):
        click.echo("\nGroups")
        for sub in item["groups"]:
            click.echo(f"  {sub['command']}  ({sub['commands']} commands)")
    if item.get("commands"):
        click.echo("\nCommands")
        for command in item["commands"]:
            click.echo(f"  {command['command']}  {command['summary']}")
    click.echo("\nRun morta describe on any of them for its arguments, options and an example.")


def _print_entry(item: dict[str, Any]) -> None:
    click.echo(item["command"])
    click.echo(f"\n{item['summary']}")
    if item.get("description"):
        click.echo(f"\n{item['description']}")
    if item.get("method"):
        click.echo(f"\n{item['method']} {item['path']}")
    if item.get("arguments"):
        click.echo("\nArguments")
        for argument in item["arguments"]:
            detail = ", ".join(filter(None, (argument["type"], *(argument.get("enum") or []))))
            click.echo(f"  {argument['name']}  ({detail})  {argument.get('description', '')}".rstrip())
    if item.get("options"):
        click.echo("\nOptions")
        for option in item["options"]:
            flags = ", ".join(filter(None, (option["type"], "required" if option.get("required") else "")))
            click.echo(f"  {option['flag']}  ({flags})  {option.get('description', '')}".rstrip())
    if item.get("body_schema"):
        click.echo("\nRequest body (JSON schema)")
        click.echo(json.dumps(item["body_schema"], indent=2, ensure_ascii=False))
    if item.get("destructive"):
        click.echo("\nThis changes or removes data; it asks first, so scripts need --yes.")
    click.echo("\nExample")
    click.echo(f"  {item['example']}")


@click.command(
    name="describe",
    help="Show everything about one command: its arguments, options, request body and an example.\n\n"
    "Give the command's words without morta, e.g. morta describe table views rows list.",
)
@options.global_options
@click.option("--json", "as_json", is_flag=True, help=_JSON_HELP)
@click.argument("words", nargs=-1, required=True, metavar="WORDS")
def describe_cmd(**kwargs: Any) -> None:
    ctx = _ctx(kwargs)
    manifest = generated.manifest()
    # "hub retrieve" quoted as one argument, as agents often give it, means the same as hub retrieve.
    words = [word for argument in kwargs["words"] for word in argument.split()]
    item = catalogue.find(manifest, words) or catalogue.group(manifest, words)
    if item is None:
        raise unknown_command(manifest, words)
    if ctx.output == "table":
        (_print_group if item.get("kind") == "group" else _print_entry)(item)
    else:
        output.render(ctx, item)


catalogue.register(
    "commands",
    commands_cmd,
    example="morta commands --search 'add rows' --json",
)
catalogue.register(
    "describe",
    describe_cmd,
    example="morta describe table views rows list --json",
    arguments={"words": "The command's words without morta, e.g. table views rows list."},
)
