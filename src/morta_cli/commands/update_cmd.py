"""`morta update`: replace a standalone morta with the latest release, or say how to update one installed with
a package manager (which this command never runs)."""

import contextlib
import hashlib
import os
import pathlib
import platform
import re
import stat
import sys
import tempfile
from typing import Any

import click
import httpx

from morta_cli import USER_AGENT, __version__, agent_config, catalogue, errors, output
from morta_cli.commands import options
from morta_cli.context import Ctx

DOWNLOAD_BASE = "https://morta.io/cli/download"
_CHECKSUMS = "SHA256SUMS"
_VERSION = "VERSION"
_VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
_PLATFORMS = {
    ("darwin", "arm64"): "darwin-arm64",
    ("darwin", "x86_64"): "darwin-x64",
    ("linux", "x86_64"): "linux-x64",
    ("linux", "aarch64"): "linux-arm64",
    ("linux", "arm64"): "linux-arm64",
    ("win32", "amd64"): "windows-x64",
}
_INSTALLER_HINT = "Reinstall from https://morta.io/install.sh (https://morta.io/install.ps1 on Windows)"
_PIPX = "pipx install morta-cli"  # what `morta setup` tells people to do about a temporary copy
_UPGRADE = {
    "pipx": "pipx upgrade morta-cli",
    "uv": "uv tool upgrade morta-cli",
    "pip": "pip install -U morta-cli",
}
_PACKAGE_NAMES = {
    "pipx": "pipx",
    "uv": "uv tool",
    "pip": "pip",
    "temporary": "a temporary or development copy (not a lasting install)",
}


def is_windows() -> bool:
    return sys.platform == "win32"


def is_standalone() -> bool:
    """Running as the program PyInstaller built, rather than as Python code from a package."""
    return bool(getattr(sys, "frozen", False))


def platform_name() -> str:
    """The release's name for this machine, as in morta-<platform>; the platform of the running program, so a
    Rosetta-run Intel program stays an Intel one."""
    found = _PLATFORMS.get((sys.platform, platform.machine().lower()))
    if found is None:
        # Not "usage" (exit 2): the command was typed right. Exit 1 is the closest code for "this machine can't do it".
        raise errors.CliError(
            "unsupported_platform",
            1,
            f"There's no standalone morta for {sys.platform} on {platform.machine()}",
            hint="Install it with Python instead: uv tool install morta-cli",
        )
    return found


def _running_program() -> pathlib.Path:
    return pathlib.Path(sys.executable).resolve()


def _old_copy(program: pathlib.Path) -> pathlib.Path:
    return program.with_suffix(".old")


def remove_stale_old_copy() -> None:
    """On Windows a running program can't be overwritten, so an update leaves the old one beside it as `.old`;
    the next start removes it, as that one is no longer running."""
    if is_standalone() and is_windows():
        with contextlib.suppress(OSError):
            _old_copy(_running_program()).unlink(missing_ok=True)


def _install_method() -> str:
    """How a morta that isn't standalone was installed, from where it lives: pipx and uv keep each tool in its own
    environment; a temporary or development copy is judged as `morta setup` judges the one it registers.
    """
    prefix = pathlib.Path(sys.prefix)
    parts = {part.lower() for part in prefix.parts}
    if {"pipx", "venvs"} <= parts:
        return "pipx"
    if {"uv", "tools"} <= parts:
        return "uv"
    return "temporary" if agent_config.unstable(prefix) else "pip"


def _show(ctx: Ctx, result: dict[str, Any], text: str) -> None:
    if ctx.agent or ctx.output != "table":
        output.render(ctx, result)
    elif text:
        click.echo(text)


def _update_package(ctx: Ctx) -> None:
    method = _install_method()
    command = _PIPX if method == "temporary" else _UPGRADE[method]
    result = {
        "status": "manual",
        "method": method,
        "command": command,
        "version": __version__,
    }
    if method == "temporary":
        text = (
            f"This morta (version {__version__}) is {_PACKAGE_NAMES[method]}, so there is nothing to update in place.\n"
            f"Install it, then keep it current with morta update:\n  {command}"
        )
    else:
        text = f"morta {__version__} was installed with {_PACKAGE_NAMES[method]}. To update it, run:\n  {command}"
    _show(ctx, result, text)


def _require_https(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise errors.CliError(
            "insecure_download",
            1,
            f"Refused to download from {request.url}: only https is used for updates",
            hint=_INSTALLER_HINT,
        )


def _client() -> httpx.Client:
    """Follows redirects (morta.io redirects to GitHub Releases), but never to or from anything but https."""
    return httpx.Client(
        follow_redirects=True,
        max_redirects=5,
        timeout=httpx.Timeout(30.0, read=120.0),
        headers={"User-Agent": USER_AGENT},
        event_hooks={"request": [_require_https]},
    )


def _download_failed(url: str, why: str) -> errors.CliError:
    return errors.CliError(
        "download_failed", 1, f"Couldn't download {url}: {why}", hint=_INSTALLER_HINT
    )


def _http_failure(url: str, exc: httpx.HTTPError) -> errors.CliError:
    if isinstance(exc, httpx.HTTPStatusError):
        return _download_failed(url, f"the server answered {exc.response.status_code}")
    return _download_failed(url, str(exc) or type(exc).__name__)


def _get(client: httpx.Client, url: str) -> httpx.Response:
    try:
        response = client.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise _http_failure(url, exc) from None
    return response


def _checksums(client: httpx.Client, base: str) -> dict[str, str]:
    """The release's SHA256SUMS: file name to SHA-256."""
    listed: dict[str, str] = {}
    for line in _get(client, f"{base}/{_CHECKSUMS}").text.splitlines():
        checksum, _, name = line.strip().partition(" ")
        if checksum and name.strip():
            listed[name.strip().lstrip("*")] = checksum.lower()
    return listed


def _listed(checksums: dict[str, str], name: str) -> str:
    if name not in checksums:
        raise errors.CliError(
            "download_failed", 1, f"{name} isn't listed in the release's {_CHECKSUMS}", hint=_INSTALLER_HINT
        )
    return checksums[name]


def _latest_version(client: httpx.Client, base: str, checksums: dict[str, str]) -> str:
    """The version the release is, from its VERSION file, which is checked against SHA256SUMS like a program."""
    response = _get(client, f"{base}/{_VERSION}")
    if hashlib.sha256(response.content).hexdigest() != _listed(checksums, _VERSION):
        raise errors.CliError(
            "checksum_mismatch", 1, f"{_VERSION} doesn't match its published checksum, so morta was left as it is",
            hint=_INSTALLER_HINT,
        )
    text = response.text.strip()
    if not _VERSION_PATTERN.fullmatch(text):
        raise _download_failed(f"{base}/{_VERSION}", f"'{text}' is not a version")
    return text


def _version_key(version: str) -> tuple[int, ...]:
    """Versions as numbers to compare; a development version such as 0.0.0.dev0 counts as its release numbers."""
    found = _VERSION_PATTERN.match(version)
    return tuple(int(part) for part in found.group(0).split(".")) if found else (0, 0, 0)


def _sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(
    client: httpx.Client, url: str, folder: pathlib.Path
) -> tuple[pathlib.Path, str]:
    """The file at `url`, written to a new file in `folder` (the program's own folder, so it can be renamed into
    place), and its SHA-256."""
    try:
        handle, name = tempfile.mkstemp(dir=folder, prefix=".morta-update-")
    except OSError as exc:
        raise _cannot_write(folder, exc) from exc
    temporary, digest = pathlib.Path(name), hashlib.sha256()
    try:
        with os.fdopen(handle, "wb") as stream, client.stream("GET", url) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                stream.write(chunk)
                digest.update(chunk)
            stream.flush()
            os.fsync(stream.fileno())  # on disk before it replaces the program
    except BaseException as exc:
        temporary.unlink(missing_ok=True)
        if isinstance(exc, httpx.HTTPError):
            raise _http_failure(url, exc) from None
        raise
    return temporary, digest.hexdigest()


def _put_in_place(new: pathlib.Path, program: pathlib.Path) -> None:
    """Rename `new` over `program`, atomically. Windows won't overwrite a running program but will rename it, so
    that one is moved aside to `.old` first (and back if the new one can't move in)."""
    if not is_windows():
        os.replace(new, program)
        return
    old = _old_copy(program)
    os.replace(program, old)
    try:
        os.replace(new, program)
    except BaseException:
        os.replace(old, program)
        raise


def _clear_old_copy(program: pathlib.Path) -> None:
    """Windows only: remove what an earlier update left (`.old`), before downloading anything. It is still in use
    when a morta started before that update is running."""
    if not is_windows():
        return
    old = _old_copy(program)
    try:
        old.unlink(missing_ok=True)
    except OSError:
        raise errors.CliError(
            "unexpected",
            1,
            f"{old} is the copy from an earlier update and is still running, so morta was left as it is",
            hint="Close every other morta (including agents using morta mcp), then run morta update again",
        ) from None


def _cannot_write(folder: pathlib.Path, exc: OSError | None = None) -> errors.CliError:
    why = f" ({exc.strerror})" if exc is not None and exc.strerror else ""
    return errors.CliError(
        "unexpected",
        1,
        f"morta can't write to {folder}{why}, so it was left as it is",
        hint="Run the update as a user who can change that folder, or reinstall from https://morta.io/install.sh",
    )


def _update_standalone(ctx: Ctx) -> None:
    program, name = _running_program(), platform_name()
    asset = f"morta-{name}{'.exe' if name.startswith('windows') else ''}"
    # MORTA_DOWNLOAD_BASE is for development and tests (a local https server or mirror); it must be https too.
    base = (os.environ.get("MORTA_DOWNLOAD_BASE") or DOWNLOAD_BASE).rstrip("/")
    result: dict[str, Any] = {"platform": name, "path": str(program)}
    if ctx.dry_run:
        result = {
            "status": "dry-run",
            "from": __version__,
            **result,
            "download": [f"{base}/{asset}", f"{base}/{_CHECKSUMS}", f"{base}/{_VERSION}"],
        }
        text = (
            f"Would download {base}/{asset} (and {_VERSION}), check them against {base}/{_CHECKSUMS},\n"
            f"and replace {program} with it unless it is already the latest or newer. Nothing was changed."
        )
        _show(ctx, result, text)
        return
    if not os.access(program.parent, os.W_OK):
        raise _cannot_write(program.parent)
    _clear_old_copy(program)
    with _client() as client, ctx.working("Downloading the latest morta..."):
        checksums = _checksums(client, base)
        expected = _listed(checksums, asset)
        if _sha256(program) == expected:
            result = {"status": "current", "version": __version__, **result}
            _show(ctx, result, f"morta is up to date (morta-cli {__version__}).")
            return
        latest = _latest_version(client, base, checksums)
        if _version_key(latest) < _version_key(__version__):
            result = {"status": "newer", "version": __version__, "latest": latest, **result}
            text = (
                f"This morta (morta-cli {__version__}) is already newer than the latest release ({latest}), "
                "so it was left as it is."
            )
            _show(ctx, result, text)
            return
        new, actual = _download(client, f"{base}/{asset}", program.parent)
    try:
        if actual != expected:
            raise errors.CliError(
                "checksum_mismatch",
                1,
                f"{asset} doesn't match its published checksum, so morta was left as it is",
                hint="Try again; if it keeps happening, reinstall from https://morta.io/install.sh",
            )
        os.chmod(new, stat.S_IMODE(program.stat().st_mode))
        try:
            _put_in_place(new, program)
        except OSError as exc:
            raise _cannot_write(program.parent, exc) from exc
    finally:
        new.unlink(missing_ok=True)
    _show(ctx, {"status": "updated", "from": __version__, "to": latest, **result}, "")
    output.done(ctx, f"Updated morta to morta-cli {latest} (it was {__version__}).")


@click.command(
    name="update",
    help="Update morta to the latest release, or show how if it was installed with a package manager.",
)
@options.global_options
def update_cmd(**kwargs: Any) -> None:
    """A standalone program is replaced in place once its SHA-256 matches the release's. One installed with uv,
    pipx or pip is never touched by this command: it prints the command to run."""
    ctx = options.resolve_ctx(kwargs)
    if is_standalone():
        _update_standalone(ctx)
    else:
        _update_package(ctx)


catalogue.register("update", update_cmd, example="morta update --dry-run")
