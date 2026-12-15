import contextlib
import dataclasses
import os
import sys
import threading
from collections.abc import Iterator, Mapping
from typing import Any, Literal, cast

import click

from morta_cli import USER_AGENT, config, http, mascot
from morta_cli.mascot import spinner

OutputMode = Literal["table", "json", "csv", "yaml"]
OUTPUT_MODES: tuple[OutputMode, ...] = ("table", "json", "csv", "yaml")
_FALSE_WORDS = frozenset({"", "0", "false", "no", "off"})
AGENT_META_KEY = "morta.agent"
LEAF_CTX_META_KEY = "morta.leaf_ctx"


class RegionType(click.ParamType):
    """uk and ca are advertised; the internal staging and dev regions are accepted but not listed."""

    name = "region"

    def get_metavar(self, param: click.Parameter, *args: Any, **kwargs: Any) -> str:
        return "[uk|ca]"

    def convert(self, value: Any, param: click.Parameter | None, ctx: click.Context | None) -> str:
        region = str(value).lower()
        if region not in config.REGIONS:
            self.fail(f"{value!r} is not one of 'uk', 'ca'.", param, ctx)
        return region


def split_names(text: str | None) -> list[str] | None:
    """A comma-separated list such as `name, owner.name`, without blanks; None when it names nothing."""
    return [name for name in (part.strip() for part in (text or "").split(",")) if name] or None


def stdout_isatty() -> bool:
    return sys.stdout.isatty()


def stdin_isatty() -> bool:
    """Whether a question can be answered: with stdin piped or closed, a prompt would only read end-of-file."""
    return sys.stdin is not None and sys.stdin.isatty()


def detect_agent(stdout_isatty: bool, output_flag: str | None, env: Mapping[str, str]) -> bool:
    """Agent mode: stdout is not a terminal, --output json, or MORTA_AGENT set."""
    return not stdout_isatty or output_flag == "json" or env.get("MORTA_AGENT", "").strip().lower() not in _FALSE_WORDS


@dataclasses.dataclass
class Ctx:
    profile: config.Profile
    output: OutputMode
    fields: list[str] | None
    agent: bool
    quiet: bool
    yes: bool
    dry_run: bool
    mascot: bool
    api_key: str | None = None
    _client: http.Client | None = dataclasses.field(default=None, init=False, repr=False)
    _spinner: spinner.Spinner | None = dataclasses.field(default=None, init=False, repr=False)
    _client_lock: threading.Lock = dataclasses.field(default_factory=threading.Lock, init=False, repr=False)

    def client(self) -> http.Client:
        """The HTTP client, built (and the API key resolved) on first use; a rejected key drops it, so the next call
        reads the key again (the MCP server outlives a `morta login`)."""
        with self._client_lock:
            if self._client is None:
                self._client = http.Client(
                    self.profile.api_url,
                    config.resolve_api_key(self.api_key, self.profile),
                    user_agent=USER_AGENT,
                    on_retry=self._on_retry,
                    on_unauthorized=self._forget_client,
                )
            return self._client

    def _forget_client(self) -> None:
        with self._client_lock:
            self._client = None

    def _on_retry(self, status: int, wait_seconds: float) -> None:
        if self._spinner is not None:
            self._spinner.waiting(wait_seconds)

    @contextlib.contextmanager
    def working(self, label: str) -> Iterator[None]:
        """Mort's spinner on stderr while the block runs; nothing for agents, --quiet or MORTA_NO_MASCOT."""
        if not self.mascot:
            yield
            return
        with spinner.Spinner(mascot.console(sys.stderr), label=label) as active:
            self._spinner = active
            try:
                yield
            finally:
                self._spinner = None

    def describe_request(self, method: str, path: str, params: dict[str, Any] | None, json: Any) -> dict[str, Any]:
        """What --dry-run shows; needs no API key, as the key is never part of it."""
        return http.Client(self.profile.api_url, "", user_agent=USER_AGENT).describe(method, path, params, json)


def build_ctx(
    *,
    agent: bool,
    profile_name: str | None,
    region: str | None,
    api_key: str | None,
    output: str | None,
    fields: str | None,
    quiet: bool,
    yes: bool,
    dry_run: bool,
) -> Ctx:
    profile = config.load().profile(profile_name)
    if region:
        profile = dataclasses.replace(
            profile, region=region, api_url=os.environ.get("MORTA_API_URL") or config.REGIONS[region]
        )
    mode = output or (profile.output if profile.output in OUTPUT_MODES else None)
    return Ctx(
        profile=profile,
        output=cast(OutputMode, mode or ("json" if agent else "table")),
        fields=split_names(fields),
        agent=agent,
        quiet=quiet,
        yes=yes,
        dry_run=dry_run,
        mascot=not (agent or quiet or os.environ.get("MORTA_NO_MASCOT")),
        api_key=api_key,
    )


GLOBAL_OPTION_NAMES = ("profile", "region", "api_key", "output", "fields", "quiet", "yes", "dry_run")


def merge_globals(click_ctx: click.Context, leaf: Mapping[str, Any]) -> Ctx:
    """The Ctx for a command that also took the global options itself: leaf values override the root's."""
    given = {name: value for name, value in leaf.items() if value not in (None, False)}
    if not given:
        return cast(Ctx, click_ctx.obj)
    root = click_ctx.find_root()
    values = {name: root.params.get(name) for name in GLOBAL_OPTION_NAMES}
    values["quiet"] = values["quiet"] or given.get("quiet", False)
    values["yes"] = values["yes"] or given.get("yes", False)
    values["dry_run"] = values["dry_run"] or given.get("dry_run", False)
    values.update({name: value for name, value in given.items() if value is not True})
    agent = detect_agent(stdout_isatty(), values["output"], os.environ)
    root.meta[AGENT_META_KEY] = agent
    return build_ctx(
        agent=agent,
        profile_name=values["profile"],
        region=values["region"],
        api_key=values["api_key"],
        output=values["output"],
        fields=values["fields"],
        quiet=bool(values["quiet"]),
        yes=bool(values["yes"]),
        dry_run=bool(values["dry_run"]),
    )
