"""What is said of a stop that could not be announced."""

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisAway

from plimsoll_api.routers import runs
from plimsoll_contracts.agent import Command


async def test_what_is_decided_is_no_failure_when_it_cannot_be_announced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer was "the request was not applied", and the load ended seven seconds later."""
    told: list[str] = []
    first, second = uuid.uuid4(), uuid.uuid4()

    async def announce(channel: str, payload: dict[str, str]) -> None:
        if str(first) in channel:
            raise RedisAway("no answer")
        told.append(payload["command"])

    bus: Any = SimpleNamespace(announce=announce)
    monkeypatch.setattr(runs, "get_bus", lambda: bus)
    await runs._tell([first], Command.STOP)
    await runs._tell([first, second], Command.CANCEL)
    assert told == [Command.CANCEL.value]
