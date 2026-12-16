import dataclasses
import hashlib
import pathlib
import re
from collections.abc import Iterator, Sequence
from typing import Any, Optional

from morta_cli import manifest as runtime
from morta_cli.build import manifest as build_manifest

FIRST_VERSION = "1.0.0"


def next_version(
    previous: Optional[runtime.Manifest],
    current: runtime.Manifest,
    previous_source_sha: Optional[str],
    source_sha: str,
) -> Optional[str]:
    """The version to release, or None when nothing changed since `previous`."""
    if previous is None:
        return FIRST_VERSION
    major, minor, patch = (int(part) for part in previous.version.split("."))
    removed, added = _command_changes(previous, current)
    if removed:
        return f"{major + 1}.0.0"
    if added:
        return f"{major}.{minor + 1}.0"
    if current.operations != previous.operations or source_sha != previous_source_sha:
        return f"{major}.{minor}.{patch + 1}"
    return None


def _command_changes(previous: runtime.Manifest, current: runtime.Manifest) -> tuple[bool, bool]:
    """(something a script that worked before could now fail on or do differently, something new can be called)."""
    removed = added = False
    for old in previous.operations:
        new = current.find(old.command)
        if new is None:
            removed = True
            continue
        breaks, adds = _operation_changes(old, new)
        removed, added = removed or breaks, added or adds
    added = added or any(previous.find(op.command) is None for op in current.operations)
    return removed, added


def _operation_changes(old: runtime.Operation, new: runtime.Operation) -> tuple[bool, bool]:
    """How one command changed under the same name: (breaks an invocation that worked, adds to what it takes).

    Breaking: another method or route (the same words do something else, or take other IDs), a confirmation
    it didn't need, a flag gone, a flag or the body newly required, a flag taking another type of value or fewer
    choices, a file upload starting or stopping, paging gone (its flags go with it), or a body (`--data`) that
    lost a field, typed one differently or newly requires one, at any depth. Adding: a new optional flag or body
    field, a flag, field or body no longer required, more choices, paging where there was none, or no more
    confirmation.
    """
    body_breaks, body_adds = _body_changes(old.body_schema, new.body_schema)
    old_flags, new_flags = _flag_specs(old), _flag_specs(new)
    gone, came = old_flags.keys() - new_flags.keys(), new_flags.keys() - old_flags.keys()
    kept = old_flags.keys() & new_flags.keys()
    breaks = (
        old.method != new.method
        or _route(old) != _route(new)
        or (new.destructive and not old.destructive)
        or old.multipart != new.multipart
        or (new.body_required and not old.body_required)
        or (old.paging is not None and new.paging != old.paging)
        or bool(gone)
        or any(new_flags[flag].required for flag in came)
        or any(_narrower(old_flags[flag], new_flags[flag]) for flag in kept)
        or body_breaks
    )
    adds = (
        bool(came)
        or (old.destructive and not new.destructive)
        or (old.body_required and not new.body_required)
        or (old.paging is None and new.paging is not None)
        or any(_wider(old_flags[flag], new_flags[flag]) for flag in kept)
        or body_adds
    )
    return breaks, adds


@dataclasses.dataclass(frozen=True)
class _BodyField:
    type: Optional[str]
    required: bool


_BODY_DEPTH = 12  # deeper than any Morta body; a resolved schema that refers to itself ends sooner


def _body_shape(schema: Optional[dict[str, Any]]) -> dict[str, _BodyField]:
    """Every field of a request body by its path (`cells[].value`): its type and whether its object requires it."""
    shape: dict[str, _BodyField] = {}

    def walk(node: Any, path: str, required: bool, depth: int) -> None:
        if not isinstance(node, dict) or depth > _BODY_DEPTH:
            return
        if path:
            shape[path] = _BodyField(build_manifest.schema_type(node), required)
        needed = set(node.get("required") or [])
        for name, field in (node.get("properties") or {}).items():
            walk(field, f"{path}.{name}" if path else name, name in needed, depth + 1)
        walk(node.get("items"), f"{path}[]", False, depth + 1)

    walk(schema, "", False, 0)
    return shape


def _parent(path: str) -> str:
    return path[:-2] if path.endswith("[]") else path.rpartition(".")[0]


def _body_changes(
    old_schema: Optional[dict[str, Any]], new_schema: Optional[dict[str, Any]]
) -> tuple[bool, bool]:
    """(a body that was accepted can now be refused, the body takes something new). A new required field counts
    only where its parent was already there: under a new parent it is part of something new and optional."""
    old, new = _body_shape(old_schema), _body_shape(new_schema)
    retyped = any(
        path in new and None not in (field.type, new[path].type) and field.type != new[path].type
        for path, field in old.items()
    )
    breaks = (
        any(path not in new for path in old)
        or retyped
        or any(new[path].required and not field.required for path, field in old.items() if path in new)
        or any(field.required and (_parent(path) == "" or _parent(path) in old) for path, field in new.items() if path not in old)
    )
    adds = any(path not in old for path in new) or any(
        field.required and not new[path].required for path, field in old.items() if path in new
    )
    return breaks, adds


@dataclasses.dataclass(frozen=True)
class _FlagSpec:
    """What a flag accepts: what a caller relies on when it passes the flag, or leaves it out."""

    type: str
    is_array: bool
    required: bool
    enum: Optional[frozenset[str]]


def _flag_specs(op: runtime.Operation) -> dict[str, _FlagSpec]:
    specs = {
        p.flag: _FlagSpec(p.type, p.is_array, p.required, frozenset(p.enum) if p.enum else None)
        for p in op.params
        if p.location != "path"
    }
    for f in op.body_fields:
        specs.setdefault(f.flag, _FlagSpec(f.type, False, f.required, frozenset(f.enum) if f.enum else None))
    return specs


def _route(op: runtime.Operation) -> str:
    """The path with its parameters unnamed: the IDs are passed by position, so renaming one changes nothing."""
    return re.sub(r"\{[^}]+\}", "{}", op.path)


def _narrower(old: _FlagSpec, new: _FlagSpec) -> bool:
    """Whether a value the flag took before, or leaving it out, can now be refused. A flag that took one value and
    now takes it repeated still takes the one, so only the reverse counts."""
    fewer_choices = new.enum is not None and (old.enum is None or not old.enum <= new.enum)
    return (
        old.type != new.type
        or (old.is_array and not new.is_array)
        or (new.required and not old.required)
        or fewer_choices
    )


def _wider(old: _FlagSpec, new: _FlagSpec) -> bool:
    """Whether the flag now takes something it refused before."""
    more_choices = old.enum is not None and (new.enum is None or not new.enum <= old.enum)
    return (old.required and not new.required) or (new.is_array and not old.is_array) or more_choices


GENERATED_FILES = ("_manifest.json", "_build_info.json")


def source_sha(package_dir: pathlib.Path, extra_sources: Sequence[pathlib.Path] = ()) -> str:
    """sha256 over the package's files (paths and contents), minus the generated manifest and build info, and over
    every file of `extra_sources` (folders or files that ship with the package, such as the release repository's
    files), named by their path from the source's own parent. With no extra sources it is the package's alone."""
    digest = hashlib.sha256()
    files = [*_files(package_dir, package_dir, GENERATED_FILES)]
    for source in extra_sources:
        files += _files(source, source.parent)
    for relative, path in files:
        digest.update(relative.encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _files(source: pathlib.Path, base: pathlib.Path, skip: tuple[str, ...] = ()) -> Iterator[tuple[str, pathlib.Path]]:
    """The files of a folder (or the file itself) in path order, as (path from `base`, path), without bytecode."""
    for path in sorted(source.rglob("*")) if source.is_dir() else [source]:
        relative = path.relative_to(base)
        if path.is_file() and "__pycache__" not in relative.parts and relative.as_posix() not in skip:
            yield relative.as_posix(), path
