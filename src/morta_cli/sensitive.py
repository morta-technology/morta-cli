"""Operations whose response carries a secret: an agent runs them only once the user has agreed (MCP `confirm`,
`--yes` on the command line). A person at a terminal sees the secret anyway, so isn't asked."""

import re

from morta_cli.manifest import Operation

_KEY_PATH = re.compile(r"/(api-?keys?|limited-api-keys?)$")


def mints_credential(op: Operation) -> bool:
    """Whether the operation creates an API key, whose secret comes back in the response."""
    return op.method == "POST" and _KEY_PATH.search(op.path) is not None


def reveals_secret(op: Operation) -> bool:
    """Whether the response can hold a secret: a new API key, or a Hub's secrets (and its webhook signing secret)."""
    return "/secrets" in op.path or mints_credential(op)
