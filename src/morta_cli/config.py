import dataclasses
import os
import pathlib
import sys
from typing import Any, Literal

import keyring
import keyring.backends.fail
import keyring.errors
import platformdirs
import tomli_w

from morta_cli import config_files, errors

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

REGIONS: dict[str, str] = {
    "uk": "https://api.morta.io",
    "ca": "https://api.ca.morta.io",
    "staging": "https://api.staging.morta.io",
    "dev": "https://api.dev.morta.io",
}
DEFAULT_PROFILE = "default"
DEFAULT_REGION = "uk"
KEYRING_SERVICE = "morta-cli"


@dataclasses.dataclass
class Profile:
    name: str
    region: str
    api_url: str
    output: str | None


@dataclasses.dataclass
class Config:
    profiles: dict[str, Profile] = dataclasses.field(default_factory=dict)
    default_profile: str | None = None

    def stored(self, name: str | None) -> Profile:
        """The profile as saved in the file (name: else MORTA_PROFILE, else the chosen default, else "default")."""
        name = name or os.environ.get("MORTA_PROFILE") or self.default_profile or DEFAULT_PROFILE
        return self.profiles.get(name) or Profile(name, DEFAULT_REGION, REGIONS[DEFAULT_REGION], None)

    def profile(self, name: str | None) -> Profile:
        """`stored`, with MORTA_API_URL applied."""
        found = self.stored(name)
        return dataclasses.replace(found, api_url=os.environ.get("MORTA_API_URL") or found.api_url)


def config_dir() -> pathlib.Path:
    override = os.environ.get("MORTA_CONFIG_DIR")
    return pathlib.Path(override) if override else pathlib.Path(platformdirs.user_config_dir("morta"))


def _read_toml(path: pathlib.Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise errors.CliError(
            "usage", 2, f"Your Morta config file {path} isn't valid TOML: {exc}", hint="Fix or delete the file"
        ) from exc


def _write_private(path: pathlib.Path, data: dict[str, Any]) -> None:
    """Write TOML readable only by the owner; the file never exists with a wider mode, and nothing already in the
    folder is written into (`config_files.replace_file`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    config_files.replace_file(path, tomli_w.dumps(data).encode("utf-8"))


def _profile_from_table(name: str, table: dict[str, Any]) -> Profile:
    region = table.get("region", DEFAULT_REGION)
    if region not in REGIONS:
        raise errors.CliError(
            "usage",
            2,
            f'Unknown region "{region}" in profile "{name}"',
            hint='Use region "uk" or "ca"',
        )
    return Profile(name, region, table.get("api_url", REGIONS[region]), table.get("output"))


def load() -> Config:
    raw = _read_toml(config_dir() / "config.toml")
    profiles = {name: _profile_from_table(name, table) for name, table in raw.get("profiles", {}).items()}
    return Config(profiles, raw.get("default_profile"))


def save(cfg: Config) -> None:
    tables: dict[str, dict[str, str]] = {}
    for name, profile in cfg.profiles.items():
        tables[name] = {"region": profile.region}
        if profile.api_url != REGIONS[profile.region]:
            tables[name]["api_url"] = profile.api_url
        if profile.output:
            tables[name]["output"] = profile.output
    data: dict[str, Any] = {"profiles": tables}
    if cfg.default_profile:
        data = {"default_profile": cfg.default_profile, **data}
    _write_private(config_dir() / "config.toml", data)


def _credentials_path() -> pathlib.Path:
    return config_dir() / "credentials"


def _file_keys() -> dict[str, dict[str, str]]:
    return _read_toml(_credentials_path()).get("profiles", {})


def _keyring_available() -> bool:
    return not isinstance(keyring.get_keyring(), keyring.backends.fail.Keyring)


def storage_kind() -> Literal["keyring", "file"]:
    """Where `store_api_key` would put a key right now."""
    return "keyring" if _keyring_available() else "file"


def key_location(profile: Profile) -> Literal["keyring", "file"]:
    """Where the profile's key is kept once `store_api_key` has saved it: in the credentials file, or the keychain."""
    return "file" if profile.name in _file_keys() else "keyring"


def _keyring_key(profile: Profile) -> str | None:
    try:
        return keyring.get_password(KEYRING_SERVICE, profile.name)
    except keyring.errors.KeyringError:
        return None


def _clean(key: str | None) -> str:
    """A key as it must be sent: a pasted one often carries a trailing space or newline, which isn't a legal header."""
    return (key or "").strip()


def resolve_api_key(cli_key: str | None, profile: Profile) -> str:
    """Return the API key: argument, then MORTA_API_KEY, then keychain, then credentials file."""
    key = (
        _clean(cli_key)
        or _clean(os.environ.get("MORTA_API_KEY"))
        or _clean(_keyring_key(profile))
        or _clean(_file_keys().get(profile.name, {}).get("api_key"))
    )
    if not key:
        raise errors.CliError("unauthenticated", 5, "No API key found", hint=errors.NOT_SIGNED_IN_HINT)
    return key


def store_api_key(profile: Profile, key: str) -> Literal["keyring", "file"]:
    if _keyring_available():
        try:
            keyring.set_password(KEYRING_SERVICE, profile.name, key)
        except keyring.errors.KeyringError:
            pass
        else:
            _forget_file_key(profile)  # an older plaintext copy, from a sign-in when there was no keychain
            return "keyring"
    path = _credentials_path()
    keys = _file_keys()
    keys[profile.name] = {"api_key": key}
    _write_private(path, {"profiles": keys})
    return "file"


def forget_api_key(profile: Profile) -> None:
    try:
        keyring.delete_password(KEYRING_SERVICE, profile.name)
    except keyring.errors.KeyringError:
        pass
    _forget_file_key(profile)


def _forget_file_key(profile: Profile) -> None:
    keys = _file_keys()
    if keys.pop(profile.name, None) is not None:
        _write_private(_credentials_path(), {"profiles": keys})
