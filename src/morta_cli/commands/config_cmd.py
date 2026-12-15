import dataclasses
from typing import Any

import click

from morta_cli import catalogue, config, context, errors, output
from morta_cli.commands import options

KEYS = ("region", "output", "api_url")


def _value(profile: config.Profile, key: str) -> str | None:
    return getattr(profile, key)


def _checked(key: str, value: str) -> str:
    if key == "region" and value not in config.REGIONS:
        raise errors.CliError("usage", 2, f'"{value}" is not a region', hint='Use "uk" or "ca"')
    if key == "output" and value not in context.OUTPUT_MODES:
        hint = f"Use one of {', '.join(context.OUTPUT_MODES)}"
        raise errors.CliError("usage", 2, f'"{value}" is not an output format', hint=hint)
    if key == "api_url" and not value.startswith(("http://", "https://")):
        hint = "Use a full URL such as https://api.morta.io"
        raise errors.CliError("usage", 2, f'"{value}" is not a URL', hint=hint)
    return value


def _key_argument(f: Any) -> Any:
    return click.argument("key", type=click.Choice(KEYS))(f)


@click.group(help="Read and change the saved settings of a profile.")
def config_group() -> None:
    pass


@config_group.command("get", help="Print one setting of the current profile.")
@options.global_options
@_key_argument
def get(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    key = kwargs["key"]
    value = _value(config.load().stored(ctx.profile.name), key)
    if ctx.agent:
        output.render(ctx, {key: value})
    elif value is not None:
        click.echo(value)


@config_group.command("set", help="Change one setting of the current profile.")
@options.global_options
@_key_argument
@click.argument("value")
def set_value(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    key, value = kwargs["key"], _checked(kwargs["key"], kwargs["value"])
    cfg = config.load()
    profile = cfg.stored(ctx.profile.name)
    changes = {key: value}
    if key == "region":
        changes["api_url"] = config.REGIONS[value]
    if ctx.dry_run:
        output.render(ctx, {"would": f'set {key} to {value} for profile "{profile.name}"', "changes": changes})
        return
    cfg.profiles[profile.name] = dataclasses.replace(profile, **changes)
    config.save(cfg)
    if ctx.agent:
        output.render(ctx, {"profile": profile.name, key: value})
    else:
        click.echo(f'Set {key} to {value} for profile "{profile.name}"')


@config_group.command("list", help="Show every setting of the current profile.")
@options.global_options
def list_settings(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    cfg = config.load()
    profile = cfg.stored(ctx.profile.name)
    output.render(
        ctx,
        {
            "profile": profile.name,
            "default_profile": cfg.default_profile or config.DEFAULT_PROFILE,
            **{key: _value(profile, key) for key in KEYS},
        },
    )


@config_group.command("use-profile", help="Make a profile the one used when --profile and MORTA_PROFILE aren't given.")
@options.global_options
@click.argument("name")
def use_profile(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    name = kwargs["name"]
    cfg = config.load()
    if name not in cfg.profiles and name != config.DEFAULT_PROFILE:
        raise errors.CliError(
            "usage", 2, f'There is no profile called "{name}"', hint=f'Create it with "morta login --profile {name}"'
        )
    if ctx.dry_run:
        output.render(ctx, {"would": f'make "{name}" the default profile'})
        return
    cfg.default_profile = name
    config.save(cfg)
    if ctx.agent:
        output.render(ctx, {"default_profile": name})
    else:
        click.echo(f'Now using profile "{name}"')


_KEY_HELP = {"key": "The setting: region, output or api_url."}
catalogue.register("config get", get, example="morta config get region", arguments=_KEY_HELP)
catalogue.register(
    "config set",
    set_value,
    example="morta config set region ca",
    arguments={**_KEY_HELP, "value": "The new value."},
)
catalogue.register("config list", list_settings, example="morta config list")
catalogue.register(
    "config use-profile",
    use_profile,
    example="morta config use-profile <name>",
    arguments={"name": "The profile to make the default."},
)
