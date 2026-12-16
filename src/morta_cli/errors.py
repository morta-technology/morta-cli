from typing import Any

import httpx

NOT_SIGNED_IN_HINT = 'Run "morta login" or set MORTA_API_KEY'

# status -> (code, exit_code); anything else >= 400 is "unexpected"
_BY_STATUS: dict[int, tuple[str, int]] = {
    400: ("validation", 8),
    401: ("unauthenticated", 5),
    403: ("forbidden", 4),
    404: ("not_found", 3),
    422: ("validation", 8),
    429: ("rate_limited", 6),
}
# What to do next, for each kind of failure the API can send: an agent reads it as the next step to take.
_HINTS: dict[str, str] = {
    "validation": 'Check the arguments and --data against "morta describe <command>"',
    "unauthenticated": NOT_SIGNED_IN_HINT,
    "forbidden": "The API key's user doesn't have the role this needs: ask an Owner of the Hub to give it",
    "not_found": "Check the ID or link: a list command, such as morta user hubs list, shows what you can reach",
    "rate_limited": "Wait a minute, then run it again",
    "server_error": "Run it again in a minute; if it keeps failing, contact support@morta.io",
}


class CliError(Exception):
    def __init__(
        self,
        code: str,
        exit_code: int,
        message: str,
        *,
        status: int | None = None,
        hint: str | None = None,
        field_errors: list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.status = status
        self.message = message
        self.hint = hint
        # What the API said was wrong with each field (`detail.errors`: `{"attribute", "messages"}` objects), so an
        # agent can fix the request without guessing.
        self.field_errors = field_errors


def _json_object(resp: httpx.Response) -> dict[str, Any] | None:
    """The response's body when it is a JSON object, else None."""
    try:
        body: Any = resp.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _message_from_body(resp: httpx.Response) -> str | None:
    body = _json_object(resp)
    if body is None:
        return None
    for key in ("message", "error", "detail"):
        value = body.get(key)
        if isinstance(value, dict):
            value = value.get("message")
        if isinstance(value, str) and value:
            return value
    return None


def _field_errors(resp: httpx.Response) -> list[Any] | None:
    """The per-field errors the API sends with a validation failure (`detail.errors`), or None."""
    body = _json_object(resp)
    detail = body.get("detail") if body is not None else None
    found = detail.get("errors") if isinstance(detail, dict) else None
    return found if isinstance(found, list) and found else None


def from_response(resp: httpx.Response) -> CliError:
    status = resp.status_code
    if status in _BY_STATUS:
        code, exit_code = _BY_STATUS[status]
    elif status >= 500:
        code, exit_code = "server_error", 7
    else:
        code, exit_code = "unexpected", 1
    return CliError(
        code,
        exit_code,
        _message_from_body(resp) or f"HTTP {status}",
        status=status,
        hint=_HINTS.get(code),
        field_errors=_field_errors(resp),
    )
