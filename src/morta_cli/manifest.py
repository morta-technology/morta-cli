import dataclasses
import functools
import importlib.resources
import json
import pathlib
from typing import Any, Literal, Optional

Paging = Literal["token", "nextPageToken", "page_size", "page_perpage"]


@dataclasses.dataclass
class Param:
    name: str
    flag: str
    location: Literal["path", "query"]
    type: str
    required: bool
    description: str
    enum: Optional[list[str]]
    is_array: bool


@dataclasses.dataclass
class BodyField:
    name: str
    flag: str
    type: str
    required: bool
    description: str
    enum: Optional[list[str]]


@dataclasses.dataclass
class Operation:
    command: list[str]
    method: str
    path: str
    operation_id: str
    summary: str
    description: str
    params: list[Param]
    body_fields: list[BodyField]
    body_schema: Optional[dict[str, Any]]
    body_required: bool
    multipart: bool
    paging: Optional[Paging]
    destructive: bool
    aliases: list[list[str]]
    fallback_name: bool
    tags: list[str]
    lists: bool = False  # a GET that isn't paged but answers with a list, which --limit cuts client-side

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Operation":
        return cls(
            **{
                **data,
                "params": [Param(**p) for p in data["params"]],
                "body_fields": [BodyField(**f) for f in data["body_fields"]],
            }
        )


@dataclasses.dataclass
class Manifest:
    version: str
    release: str
    operations: list[Operation]

    def find(self, command: list[str]) -> Optional[Operation]:
        for op in self.operations:
            if op.command == command or command in op.aliases:
                return op
        return None

    def by_route(self, method: str, path: str) -> Operation:
        for op in self.operations:
            if op.method == method.upper() and op.path == path:
                return op
        raise KeyError(f"{method.upper()} {path}")

    def groups(self) -> dict[str, Any]:
        """Nested dict keyed by command words; leaves are Operations. Aliases are not in the tree."""
        tree: dict[str, Any] = {}
        for op in self.operations:
            node = tree
            for word in op.command[:-1]:
                node = node.setdefault(word, {})
                if isinstance(node, Operation):
                    raise ValueError(f"`{' '.join(op.command)}` sits under the command `{word}`")
            leaf = op.command[-1]
            if leaf in node:
                raise ValueError(f"`{' '.join(op.command)}` is defined twice or is also a command group")
            node[leaf] = op
        return tree

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Manifest":
        return cls(
            version=data["version"],
            release=data["release"],
            operations=[Operation.from_dict(op) for op in data["operations"]],
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def load_manifest(path: Optional[pathlib.Path] = None) -> Manifest:
    if path is None:
        path = pathlib.Path(str(importlib.resources.files(__package__) / "_manifest.json"))
    return _load(path)


@functools.lru_cache(maxsize=None)
def _load(path: pathlib.Path) -> Manifest:
    return Manifest.from_dict(json.loads(path.read_text(encoding="utf-8")))
