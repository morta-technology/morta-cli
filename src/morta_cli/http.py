import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from morta_cli import errors

MAX_ATTEMPTS = 5
MAX_BACKOFF_SECONDS = 30.0
MAX_RETRY_AFTER_SECONDS = 60.0
_IDEMPOTENT = frozenset({"GET", "HEAD", "PUT", "DELETE"})
_GATEWAY_ERRORS = frozenset({502, 503, 504})
_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


def _backoff(failed_attempts: int) -> float:
    return min(MAX_BACKOFF_SECONDS, float(2 ** (failed_attempts - 1)))


_BEARER = re.compile(r"(?i)(bearer\s+)[^'\"]*")


def _redact(text: str, key: str) -> str:
    """`text` with the API key, or anything after `Bearer`, hidden: httpx quotes a bad header value in its errors."""
    for secret in {key, key.strip()} - {""}:
        text = text.replace(secret, "***")
    return _BEARER.sub(r"\1***", text)


def _retry_after(resp: httpx.Response) -> float | None:
    """Seconds from a Retry-After header of plain digits, capped; any other form is ignored."""
    value = resp.headers.get("Retry-After", "").strip()
    if not (value.isascii() and value.isdigit()):
        return None
    return min(float(value), MAX_RETRY_AFTER_SECONDS)


class Client:
    def __init__(
        self,
        api_url: str,
        api_key: str,
        *,
        user_agent: str,
        sleep: Callable[[float], None] = time.sleep,
        on_retry: Callable[[int, float], None] | None = None,
        on_unauthorized: Callable[[], None] | None = None,
    ) -> None:
        self._base_url = api_url.rstrip("/")
        self._user_agent = user_agent
        self._sleep = sleep
        self._on_retry = on_retry
        self._on_unauthorized = on_unauthorized
        self._api_key = api_key
        self._client = httpx.Client(
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": user_agent},
            timeout=_TIMEOUT,
        )

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    def _should_retry(self, method: str, status: int) -> bool:
        # A 429 is safe to repeat for any method: Morta's rate limits (Flask-Limiter, Cloud Armor) refuse the request
        # before the endpoint runs, so nothing was written. A gateway error may come after the write, so only
        # idempotent requests are repeated then.
        return status == 429 or (status in _GATEWAY_ERRORS and method in _IDEMPOTENT)

    def _wait(self, status: int, seconds: float) -> None:
        if self._on_retry:
            self._on_retry(status, seconds)
        self._sleep(seconds)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        files: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
    ) -> httpx.Response:
        method = method.upper()
        attempt = 0
        while True:
            attempt += 1
            last = attempt == MAX_ATTEMPTS
            try:
                resp = self._client.request(
                    method, self._url(path), params=params, json=json, files=files, data=data
                )
            except httpx.TransportError as exc:
                if last or method not in _IDEMPOTENT:
                    host = httpx.URL(self._base_url).host
                    raise errors.CliError(
                        "unexpected",
                        1,
                        f"Couldn't reach {host}: {_redact(str(exc), self._api_key) or type(exc).__name__}",
                        hint='Check your connection, or the region with "morta config"',
                    ) from exc
                self._wait(503, _backoff(attempt))
                continue
            if resp.status_code < 400:
                return resp
            if resp.status_code == 401 and self._on_unauthorized:
                self._on_unauthorized()
            if last or not self._should_retry(method, resp.status_code):
                raise errors.from_response(resp)
            retry_after = _retry_after(resp) if resp.status_code == 429 else None
            self._wait(resp.status_code, _backoff(attempt) if retry_after is None else retry_after)

    def describe(
        self, method: str, path: str, params: dict[str, Any] | None, json: Any
    ) -> dict[str, Any]:
        """What `request` would send, for --dry-run; the key is never shown."""
        return {
            "method": method.upper(),
            "url": self._url(path),
            "params": params,
            "headers": {"Authorization": "Bearer ***", "User-Agent": self._user_agent},
            "json": json,
        }
