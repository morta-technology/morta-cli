"""The machine-readable command catalogue behind `morta commands` and `morta describe`.

Every entry is built from the same click parameters the real command is, so a flag listed here is a flag the
command accepts. Commands written by hand register themselves next to their definition with `register`.
"""

import dataclasses
import difflib
import re
from typing import Any

import click

from morta_cli import body
from morta_cli.commands import options as options_module
from morta_cli.manifest import Manifest, Operation

ROOT = "morta"
SEARCH_LIMIT = 10
_DATA_HELP = "JSON request body (see body_schema): a JSON string, @file.json, or - for stdin."
_SUMMARY_KEYS = ("command", "summary", "paged", "destructive", "example")
_DROPPED_SCHEMA_KEYS = frozenset({"example", "examples"})
_PLACEHOLDER_JSON = "'<json>'"


@dataclasses.dataclass(frozen=True)
class _HandWritten:
    command: click.Command
    example: str
    destructive: bool
    arguments: dict[str, str]


_REGISTRY: dict[str, _HandWritten] = {}


def register(
    path: str,
    command: click.Command,
    *,
    example: str,
    destructive: bool = False,
    arguments: dict[str, str] | None = None,
) -> None:
    """Add a hand-written command to the catalogue. `path` is its words after `morta`, e.g. "config get";
    `arguments` describes its positional arguments by lower-case name. `destructive` is for a command that
    refuses to run without --yes."""
    _REGISTRY[f"{ROOT} {path}"] = _HandWritten(command, example, destructive, arguments or {})


def hand_written() -> dict[str, dict[str, Any]]:
    """Catalogue entries of the commands registered by hand, by command."""
    return {command: _hand_written_entry(command, spec) for command, spec in _REGISTRY.items()}


def entries(manifest: Manifest) -> list[dict[str, Any]]:
    """Every command, generated and hand-written, ordered by command."""
    found = [entry(op) for op in manifest.operations] + list(hand_written().values())
    return sorted(found, key=lambda e: e["command"])


def summarise(item: dict[str, Any]) -> dict[str, Any]:
    """The short form of an entry for listings: what the command is, whether it pages or is destructive, how to call it.
    `morta describe` has the rest."""
    return {k: item[k] for k in _SUMMARY_KEYS if k in item}


def entry(op: Operation) -> dict[str, Any]:
    """The catalogue entry of one generated command."""
    params = options_module.build(op)
    paths = {options_module.dest(options_module.PATH, p.name): p for p in op.params if p.location == "path"}
    required = set(body.required_fields(op))
    body_names = {options_module.dest(options_module.BODY, f.name): f.name for f in op.body_fields}
    arguments = [
        _compact({"name": paths[p.name].name, "type": paths[p.name].type, "description": paths[p.name].description})
        for p in params
        if isinstance(p, click.Argument)
    ]
    by_dest = {
        p.name: _option_entry(p, required=p.required or body_names.get(p.name) in required)
        for p in params
        if isinstance(p, click.Option) and not _is_global(p)
    }
    flags = list(by_dest.values())
    command = " ".join([ROOT, *op.command])
    return _compact(
        {
            "command": command,
            "summary": op.summary,
            "description": "" if op.description.strip() == op.summary.strip() else op.description.strip(),
            "method": op.method,
            "path": op.path,
            "tags": op.tags,
            "arguments": arguments,
            "options": flags,
            "body_schema": _trim(op.body_schema),
            "paged": bool(op.paging),
            "destructive": op.destructive,
            "example": _example(command, op, arguments, required, by_dest),
        },
        keep=("destructive",),
    )


def _hand_written_entry(command: str, spec: _HandWritten) -> dict[str, Any]:
    arguments = []
    for param in spec.command.params:
        if isinstance(param, click.Argument):
            name = (param.metavar or param.name or "").lower()
            arguments.append(
                _compact(
                    {
                        "name": name,
                        "type": _type_name(param),
                        "enum": list(param.type.choices) if isinstance(param.type, click.Choice) else [],
                        "description": spec.arguments.get(name, ""),
                    }
                )
            )
    flags = [
        _option_entry(p, required=p.required)
        for p in spec.command.params
        if isinstance(p, click.Option) and not _is_global(p)
    ]
    help_lines = (spec.command.help or "").strip().split("\n\n", 1)
    summary = help_lines[0].strip()
    return _compact(
        {
            "command": command,
            "summary": summary,
            "description": help_lines[1].strip() if len(help_lines) > 1 else "",
            "arguments": arguments,
            "options": flags,
            "destructive": spec.destructive,
            "example": spec.example,
        },
        keep=("destructive",),
    )


def _compact(data: dict[str, Any], keep: tuple[str, ...] = ()) -> dict[str, Any]:
    return {k: v for k, v in data.items() if k in keep or v not in (None, "", [], {}, False)}


def _is_global(param: click.Parameter) -> bool:
    return (param.name or "").startswith(options_module.GLOBAL)


def _type_name(param: click.Parameter) -> str:
    if isinstance(param, click.Option) and (param.is_flag or param.secondary_opts):
        return "boolean"
    if isinstance(param.type, click.types.IntParamType):
        return "integer"
    if isinstance(param.type, click.types.FloatParamType):
        return "number"
    if isinstance(param.type, click.Path):
        return "path"
    return "string"


def _option_entry(param: click.Option, *, required: bool) -> dict[str, Any]:
    long_flags = [flag for flag in param.opts if flag.startswith("--")]
    description = _DATA_HELP if param.name == "data" else (param.help or "")
    default = param.default if isinstance(param.default, (str, int, float)) else None  # click can use a sentinel
    return _compact(
        {
            "flag": long_flags[0] if long_flags else param.opts[0],
            "negated_flag": param.secondary_opts[0] if param.secondary_opts else "",
            "type": _type_name(param),
            "required": required,
            "repeatable": param.multiple,
            "enum": list(param.type.choices) if isinstance(param.type, click.Choice) else [],
            "default": default,
            "description": description,
        }
    )


def _trim(schema: Any) -> Any:
    """The request body's JSON schema without the examples, which only cost an agent tokens."""
    if isinstance(schema, dict):
        return {k: _trim(v) for k, v in schema.items() if k not in _DROPPED_SCHEMA_KEYS}
    if isinstance(schema, list):
        return [_trim(item) for item in schema]
    return schema


def _example(
    command: str, op: Operation, arguments: list[dict[str, Any]], required: set[str], options: dict[str, dict[str, Any]]
) -> str:
    """A runnable invocation: path arguments, required query options and the body, with `<placeholders>` for the
    values. Required body fields that have a flag are given as flags; any without one go in `--data`, which
    the command merges with the flags."""
    dest, query, body_prefix = options_module.dest, options_module.QUERY, options_module.BODY
    words = [command, *(f"<{a['name']}>" for a in arguments)]
    words += [
        _flag_words(options[dest(query, p.name)])
        for p in op.params
        if p.location == "query" and p.required and dest(query, p.name) in options
    ]
    if op.multipart:
        if op.body_required:
            words.append(_flag_words(options["file"]))
        words += [_flag_words(options[dest(body_prefix, name)]) for name in sorted(required) if dest(body_prefix, name) in options]
    elif op.body_schema and op.body_required:
        flagged = [name for name in sorted(required) if dest(body_prefix, name) in options]
        words += [_flag_words(options[dest(body_prefix, name)]) for name in flagged]
        if len(flagged) < len(required) or not required:
            words.append(f"--data {_PLACEHOLDER_JSON}")
    if op.destructive:
        words.append("--yes")
    return " ".join(words)


def _flag_words(option: dict[str, Any]) -> str:
    """A flag with a placeholder for its value: nothing for a boolean, the choices for an enum."""
    flag = option["flag"]
    if option["type"] == "boolean":
        return flag
    if option.get("enum"):
        choices = f"<{'|'.join(option['enum'])}>"
        return f"{flag} '{choices}'" if " " in choices else f"{flag} {choices}"
    return f"{flag} <{flag[2:]}>"


def find(manifest: Manifest, words: list[str]) -> dict[str, Any] | None:
    """The entry for a command given as its words, with or without the leading `morta`; old names resolve too."""
    words = _without_root(words)
    op = manifest.find(words)
    if op is not None:
        return entry(op)
    return hand_written().get(command_name(words))


def command_name(words: list[str]) -> str:
    """The full name of a command given as its words, e.g. `morta table views rows list`."""
    return " ".join([ROOT, *_without_root(words)])


def group(manifest: Manifest, words: list[str]) -> dict[str, Any] | None:
    """What sits directly under a command group such as `table`: its sub-groups, with how many commands each
    holds, and its own commands. None when nothing is under it."""
    name = command_name(words)
    prefix = name + " "
    direct: list[dict[str, Any]] = []
    sub_groups: dict[str, int] = {}
    for item in entries(manifest):
        if not item["command"].startswith(prefix):
            continue
        rest = item["command"][len(prefix) :].split()
        if len(rest) == 1:
            direct.append({"command": item["command"], "summary": item["summary"]})
        else:
            sub_groups[rest[0]] = sub_groups.get(rest[0], 0) + 1
    if not direct and not sub_groups:
        return None
    return _compact(
        {
            "command": name,
            "kind": "group",
            "groups": [{"command": prefix + word, "commands": count} for word, count in sub_groups.items()],
            "commands": direct,
        }
    )


def closest(manifest: Manifest, words: list[str], limit: int = 5) -> list[str]:
    """Commands that look like what was typed: near spellings first, then what a search for the words finds."""
    typed = command_name(words)
    every = entries(manifest)
    spelled = difflib.get_close_matches(typed, [e["command"] for e in every], n=limit, cutoff=0.6)
    searched = [e["command"] for e in _search(every, " ".join(words), limit)]
    return list(dict.fromkeys([*spelled, *searched]))[:limit]


def _without_root(words: list[str]) -> list[str]:
    return words[1:] if words and words[0] == ROOT else list(words)


# Words that stand for each other when an agent searches; each row is one set of near-synonyms.
_SYNONYM_SETS = (
    {"add", "create", "insert", "upsert", "new"},
    {"update", "edit", "modify", "change", "upsert"},
    {"remove", "delete", "destroy", "truncate"},
    {"list", "get", "show", "read", "retrieve", "fetch"},
    {"export", "download", "save"},
    {"import", "upload", "load"},
    {"find", "search", "lookup"},
)
_FIELD_WEIGHTS = {"command": 4.0, "summary": 2.0, "tags": 1.0, "description": 1.0}
_SYNONYM_WEIGHT = 0.35
_NAME_BONUS = 4.0  # a query word that is itself the whole command, such as `export`
_STOP_WORDS = frozenset({"a", "an", "the", "to", "of", "in", "on", "for", "my", "me", "i", "as", "is", "with", "and"})


def search(manifest: Manifest, query: str, limit: int = SEARCH_LIMIT) -> list[dict[str, Any]]:
    """The best matches for a natural-language query, ranked: token matches over each command's name, summary,
    description and tags, with simple stemming and a small synonym table."""
    return _search(entries(manifest), query, limit)


def _search(every: list[dict[str, Any]], query: str, limit: int) -> list[dict[str, Any]]:
    terms = {term: _synonyms(term) for term in _tokens(query) - _STOP_WORDS}
    if not terms:
        return []
    scored = [(_score(e, terms), e) for e in every]
    ranked = sorted(
        (pair for pair in scored if pair[0] > 0), key=lambda p: (-p[0], len(p[1]["command"]), p[1]["command"])
    )
    return [e for _, e in ranked[:limit]]


def _score(item: dict[str, Any], terms: dict[str, set[str]]) -> float:
    fields = {
        "command": _tokens(item["command"]) - {ROOT},
        "summary": _tokens(item.get("summary", "")),
        "description": _tokens(item.get("description", "")),
        "tags": _tokens(" ".join(item.get("tags", []))),
    }
    total, matched = 0.0, 0
    for term, related in terms.items():
        direct = sum(weight for name, weight in _FIELD_WEIGHTS.items() if term in fields[name])
        indirect = sum(_SYNONYM_WEIGHT * weight for name, weight in _FIELD_WEIGHTS.items() if related & fields[name])
        total += direct + indirect + (_NAME_BONUS if fields["command"] == {term} else 0.0)
        matched += bool(direct or indirect)
    return total * matched / len(terms)


def _tokens(text: str) -> set[str]:
    return {_stem(word) for word in re.findall(r"[a-z0-9]+", text.lower())}


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _synonyms(term: str) -> set[str]:
    return {_stem(w) for group in _SYNONYM_SETS if term in {_stem(g) for g in group} for w in group} - {term}
