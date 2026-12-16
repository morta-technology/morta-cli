"""Operations whose response carries a secret: an agent runs them only once the user has agreed (MCP `confirm`,
`--yes` on the command line). A person at a terminal sees the secret anyway, so isn't asked."""

import re

from morta_cli.manifest import Operation

_KEY_PATH = re.compile(r"/(api-?keys?|limited-api-keys?)$")
# A Hub's webhooks, and the log of what they sent, as read back: each webhook's custom headers come with their values,
# and those often hold the receiver's credentials (an Authorization header). Creating or updating one only echoes
# what the caller sent, so isn't gated.
_WEBHOOKS_READ = re.compile(r"^/v1/hub/\{[^}]+\}/(sent-)?notifications$")


def mints_credential(op: Operation) -> bool:
    """Whether the operation creates an API key, whose secret comes back in the response."""
    return op.method == "POST" and _KEY_PATH.search(op.path) is not None


def reveals_webhook_headers(op: Operation) -> bool:
    """Whether the operation reads a Hub's webhooks back, custom header values included."""
    return op.method == "GET" and _WEBHOOKS_READ.match(op.path) is not None


def reveals_secret(op: Operation) -> bool:
    """Whether the response can hold a secret: a new API key, a Hub's secrets (and its webhook signing secret), or
    its webhooks' custom headers."""
    return "/secrets" in op.path or mints_credential(op) or reveals_webhook_headers(op)
