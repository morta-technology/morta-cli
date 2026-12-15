import argparse
import json
import pathlib
import shutil
import sys
import zipfile
from typing import Optional

from morta_cli import manifest as runtime
from morta_cli.build import manifest as build_manifest
from morta_cli.build import naming, spec, version

_WHEEL_MANIFEST = "morta_cli/_manifest.json"
_WHEEL_BUILD_INFO = "morta_cli/_build_info.json"


def main(argv: Optional[list[str]] = None) -> int:
    args = _parser().parse_args(argv)
    names = naming.load_names(args.names)
    try:
        previous, previous_sha = _read_previous_wheel(args.previous_wheel)
    except PreviousWheelError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    try:
        _refresh_plugin_skill(args.out_dir / "skill", args.plugin_dir or args.out_dir.parent.parent / "plugin")
    except NotAPluginError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    manifest = build_manifest.generate(spec.load(args.spec), names, previous)
    manifest.release = args.release

    for op in manifest.operations:
        if op.fallback_name:
            print(
                f"warning: {op.method} {op.path} ({op.operation_id}) has no name in sdk/generator.yml",
                file=sys.stderr,
            )

    sha = version.source_sha(args.out_dir, args.extra_source)
    new_version = version.next_version(previous, manifest, previous_sha, sha)
    if new_version is None:
        assert previous is not None
        print(f"no release: nothing changed since {previous.version}")
        return 0

    manifest.version = new_version
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "_manifest.json").write_text(json.dumps(manifest.to_dict(), indent=1) + "\n", encoding="utf-8")
    build_info = {"version": new_version, "release": args.release, "source_sha": sha}
    (args.out_dir / "_build_info.json").write_text(json.dumps(build_info, indent=1) + "\n", encoding="utf-8")
    print(f"morta-cli {new_version} ({len(manifest.operations)} operations, release {args.release})")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m morta_cli.build")
    parser.add_argument("--spec", type=pathlib.Path, required=True, help="openapi.json (or yaml)")
    parser.add_argument("--names", type=pathlib.Path, required=True, help="sdk/generator.yml")
    parser.add_argument("--previous-wheel", type=pathlib.Path, help="the last published wheel, for naming and the version bump")
    parser.add_argument("--out-dir", type=pathlib.Path, required=True, help="the morta_cli package directory")
    parser.add_argument(
        "--plugin-dir", type=pathlib.Path, help="the Claude Code plugin to copy the skill into (default: cli/plugin)"
    )
    parser.add_argument(
        "--extra-source",
        type=pathlib.Path,
        action="append",
        default=[],
        help="a file or folder that ships with the package and counts as a change to it (repeatable)",
    )
    parser.add_argument("--release", default="unreleased", help="backend release the spec came from")
    return parser


def _refresh_plugin_skill(skill: pathlib.Path, plugin_dir: pathlib.Path) -> None:
    """Make the plugin's copy of the skill the package's, file for file; nothing to do in a package without one."""
    if not skill.is_dir():
        return
    if not (plugin_dir / ".claude-plugin" / "plugin.json").is_file():
        raise NotAPluginError(
            f"{plugin_dir} has no .claude-plugin/plugin.json, so it isn't the plugin; give the plugin's folder with --plugin-dir"
        )
    copy = plugin_dir / "skills" / "morta"
    if copy.exists():
        shutil.rmtree(copy)
    shutil.copytree(skill, copy, ignore=shutil.ignore_patterns("__pycache__", ".*"))


class NotAPluginError(Exception):
    pass


class PreviousWheelError(Exception):
    pass


def _read_previous_wheel(wheel: Optional[pathlib.Path]) -> tuple[Optional[runtime.Manifest], Optional[str]]:
    if wheel is None:
        return None, None
    try:
        with zipfile.ZipFile(wheel) as archive:
            for member in (_WHEEL_MANIFEST, _WHEEL_BUILD_INFO):
                if member not in archive.namelist():
                    raise PreviousWheelError(f"previous wheel {wheel} has no {member}")
            previous = runtime.Manifest.from_dict(json.loads(archive.read(_WHEEL_MANIFEST)))
            previous_sha = json.loads(archive.read(_WHEEL_BUILD_INFO)).get("source_sha")
    except FileNotFoundError:
        raise PreviousWheelError(f"previous wheel {wheel} does not exist") from None
    except zipfile.BadZipFile:
        raise PreviousWheelError(f"previous wheel {wheel} is not a zip file") from None
    return previous, previous_sha

if __name__ == "__main__":
    sys.exit(main())
