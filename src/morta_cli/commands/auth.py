import dataclasses
import os
import sys
from typing import Any

import click

from morta_cli import USER_AGENT, catalogue, config, errors, http, mascot, output, responses
from morta_cli.commands import options
from morta_cli.context import Ctx

ME_PATH = "/v1/user/me"
_SECRET_FIELDS = ("authToken", "apiKeys")
CREATE_KEY_HINT = "Create a personal API key in Morta under your profile → Integrations, then paste it here."
_STORED_IN = {"keyring": "your system keychain"}


def _read_key(ctx: Ctx, key_stdin: bool) -> str:
    if key_stdin:
        key = sys.stdin.readline().strip()
    elif ctx.api_key or os.environ.get("MORTA_API_KEY"):
        key = (ctx.api_key or os.environ["MORTA_API_KEY"]).strip()
    elif ctx.agent:
        raise errors.CliError(
            "usage", 2, "No API key to sign in with", hint="Pipe the key in with --key-stdin, or set MORTA_API_KEY"
        )
    else:
        output.note(ctx, CREATE_KEY_HINT)
        key = click.prompt("API key", hide_input=True).strip()
    if not key:
        raise errors.CliError("usage", 2, "The API key is empty", hint=CREATE_KEY_HINT)
    return key


def _fetch_me(ctx: Ctx, key: str) -> dict[str, Any]:
    client = http.Client(ctx.profile.api_url, key, user_agent=USER_AGENT)
    try:
        with ctx.working("Checking your key"):
            data, _ = responses.get_data(client, ME_PATH)
    except errors.CliError as err:
        if err.exit_code == 5:
            err.hint = CREATE_KEY_HINT
        raise
    return data if isinstance(data, dict) else {}


def _describe(user: dict[str, Any]) -> str:
    name, email = user.get("name"), user.get("email")
    if name and email:
        return f"{name} ({email})"
    return str(name or email or "your account")


def _saved_profile(profile: config.Profile) -> config.Profile:
    """The profile to save after signing in: its stored settings, moved to the region signed in to."""
    stored = config.load().stored(profile.name)
    if stored.region == profile.region:
        return stored
    return dataclasses.replace(stored, region=profile.region, api_url=config.REGIONS[profile.region])


@click.command(help="Sign in by saving a personal API key.")
@options.global_options
@click.option("--key-stdin", is_flag=True, help="Read the API key from one line of stdin instead of prompting.")
def login(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    if ctx.dry_run:
        where = _STORED_IN.get(config.storage_kind()) or str(config.config_dir() / "credentials")
        would = f'validate the key, store it in {where} and save profile "{ctx.profile.name}"'
        output.render(ctx, {"would": would, "request": ctx.describe_request("GET", ME_PATH, None, None)})
        return
    key = _read_key(ctx, kwargs["key_stdin"])
    user = _fetch_me(ctx, key)
    profile = _saved_profile(ctx.profile)
    if config.store_api_key(profile, key) == "file":
        # Through the output layer, so a piped run's stderr stays JSON
        output.note(
            ctx,
            f"warning: no system keychain found; storing your key in {config.config_dir() / 'credentials'} "
            "(readable only by you)",
        )
    # Read back from the profile, not from the call given the key, so nothing derived from the key reaches the output.
    where = config.key_location(profile)
    cfg = config.load()
    cfg.profiles[profile.name] = profile
    config.save(cfg)
    saved = _STORED_IN.get(where) or str(config.config_dir() / "credentials")
    if ctx.agent:
        output.render(
            ctx,
            {"name": user.get("name"), "email": user.get("email"), "region": profile.region, "key_stored_in": where},
        )
        return
    mascot.say(ctx, "wave", f"Signed in as {_describe(user)} on {profile.region}", sys.stdout)
    output.note(ctx, f"Your key is saved in {saved}.")


catalogue.register("login", login, example="morta login --key-stdin")


@click.command(help="Sign out by forgetting the saved API key.")
@options.global_options
def logout(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    if ctx.dry_run:
        output.render(ctx, {"would": f'forget the saved key for profile "{ctx.profile.name}"'})
        return
    config.forget_api_key(ctx.profile)
    if ctx.agent:
        output.render(ctx, {"profile": ctx.profile.name, "signed_out": True})
        return
    click.echo(f'Signed out of profile "{ctx.profile.name}"')
    if os.environ.get("MORTA_API_KEY"):
        output.note(ctx, "MORTA_API_KEY is still set in your environment.")


catalogue.register("logout", logout, example="morta logout")


def current_user(ctx: Ctx) -> dict[str, Any]:
    """Who the key belongs to, without secrets, with the region it was used on."""
    data, _ = responses.get_data(ctx.client(), ME_PATH)
    user = {k: v for k, v in data.items() if k not in _SECRET_FIELDS} if isinstance(data, dict) else {}
    return {**user, "region": ctx.profile.region}


@click.command(help="Show who you are signed in as.")
@options.global_options
def whoami(**kwargs: Any) -> None:
    ctx = options.resolve_ctx(kwargs)
    if ctx.dry_run:
        output.render(ctx, ctx.describe_request("GET", ME_PATH, None, None))
        return
    with ctx.working("Checking who you are"):
        user = current_user(ctx)
    if ctx.output == "table" and not ctx.fields:
        user = {key: user.get(key) for key in ("name", "email", "publicId", "region")}
    output.render(ctx, user)


catalogue.register("whoami", whoami, example="morta whoami")
