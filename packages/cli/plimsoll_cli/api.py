"""The control plane, as a pipeline has to deal with it: sometimes away."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

import httpx

TIMEOUT_SECONDS = 30
# Asked again after these. A 500 is not here: it means the server broke on this
# request, and starting a load test is not something to try and see.
RETRIED = frozenset({429, 502, 503, 504})
LONGEST_PAUSE_SECONDS = 60.0
LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


class ConfigurationError(Exception):
    """What the caller gave cannot be used as it is."""


class ApiError(Exception):
    """The control plane answered, and the answer was no."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any]) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details


class Unreachable(Exception):
    """No useful answer, for longer than it was worth waiting."""


def checked_url(value: str, *, insecure: bool) -> str:
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError as exc:
        raise ConfigurationError(f"{value!r} is not an http(s) address.") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ConfigurationError(f"{value!r} is not an http(s) address.")
    if parts.username or parts.password:
        raise ConfigurationError("The address must not contain a password.")
    if parts.scheme == "http" and parts.hostname not in LOOPBACK and not insecure:
        raise ConfigurationError(
            "The API key would cross the network unencrypted. Use https, or say --insecure-http."
        )
    return value.rstrip("/")


class Api:
    def __init__(
        self,
        url: str,
        key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sleep = sleep
        self._clock = clock
        # Redirects are not followed: the key goes to the address it was meant
        # for and nowhere that address points.
        self._client = httpx.Client(
            base_url=url,
            timeout=TIMEOUT_SECONDS,
            transport=transport,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        patience: float = 60,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float = TIMEOUT_SECONDS,
    ) -> Any:
        """One answer, asked for again while the control plane is away.

        Only safe for what can be repeated: every read, `cancel`, and a start
        that carries an Idempotency-Key.
        """
        give_up = self._clock() + patience
        pause = 1.0
        while True:
            wait = pause
            try:
                response = self._client.request(
                    method,
                    f"/api/v1/{path}",
                    headers=headers,
                    params=params,
                    json=json,
                    timeout=timeout,
                )
            except httpx.RequestError as exc:
                problem = f"{type(exc).__name__}: {exc}"
            else:
                advice = response.headers.get("Retry-After", "")
                advised = float(advice) if advice.isdigit() else None
                again = response.status_code in RETRIED or (
                    # An earlier attempt with this key is still being answered.
                    response.status_code == 409 and advised is not None
                )
                if not again:
                    return _answer(response)
                problem = f"HTTP {response.status_code}"
                wait = max(pause, advised or 0)
            if self._clock() + wait > give_up:
                raise Unreachable(f"The control plane is not answering ({problem}).")
            self._sleep(wait)
            pause = min(pause * 2, LONGEST_PAUSE_SECONDS)

    def pages(self, path: str) -> Iterator[dict[str, Any]]:
        cursor: str | None = None
        while True:
            params = {"limit": 200, **({"cursor": cursor} if cursor else {})}
            page = self.request("GET", path, params=params)
            yield from page["items"]
            cursor = page.get("nextCursor")
            if not cursor:
                return

    def find_test(self, wanted: str) -> dict[str, Any]:
        """By id, or as PROJECTKEY/Test name."""
        try:
            test_id = uuid.UUID(wanted)
        except ValueError:
            pass
        else:
            found: dict[str, Any] = self.request("GET", f"tests/{test_id}")
            return found

        key, slash, name = wanted.partition("/")
        if not (key and slash and name):
            raise ConfigurationError(f"{wanted!r} is neither a test id nor PROJECTKEY/Test name.")
        project = next((p for p in self.pages("projects") if p["projectKey"] == key), None)
        if project is None:
            raise ConfigurationError(f"There is no project {key!r} that this key can see.")
        tests = [t for t in self.pages(f"projects/{project['id']}/tests") if t["name"] == name]
        if len(tests) != 1:
            problem = "no test" if not tests else "more than one test"
            raise ConfigurationError(f"Project {key} has {problem} called {name!r}.")
        return tests[0]

    def own_key(self) -> dict[str, Any]:
        """What this key is. Asked once and briefly: nothing depends on it."""
        mine: dict[str, Any] = self.request("GET", "api-keys/current", patience=0, timeout=5)
        return mine

    def start(
        self,
        test_id: str,
        idempotency_key: str,
        ref: str | None = None,
        *,
        check: bool = False,
        patience: float = 60,
        timeout: float = TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        asked: dict[str, Any] = {"ref": ref} if ref else {}
        if check:
            asked["check"] = True
        started: dict[str, Any] = self.request(
            "POST",
            f"tests/{test_id}/runs",
            headers={"Idempotency-Key": idempotency_key},
            json=asked or None,
            patience=patience,
            timeout=timeout,
        )
        return started

    def cancel(self, run_id: str) -> None:
        # Quickly: a pipeline that is being cancelled is killed seconds later.
        self.request("POST", f"runs/{run_id}/cancel", patience=4, timeout=3)


def _answer(response: httpx.Response) -> Any:
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.is_success and body is not None:
        return body
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        # A proxy's page, or not Plimsoll at all.
        raise ApiError(
            response.status_code,
            "",
            f"The address answered HTTP {response.status_code}, but not as Plimsoll does.",
            {},
        )
    raise ApiError(
        response.status_code,
        str(error.get("code", "")),
        str(error.get("message", "")),
        error.get("details") or {},
    )
