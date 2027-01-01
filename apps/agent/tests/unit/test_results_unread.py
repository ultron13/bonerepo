"""Load that nobody can count is ended, and not left to run to its time."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from plimsoll_agent import __main__ as agent
from plimsoll_agent.clock import Clock
from plimsoll_agent.jtl import JtlReader
from plimsoll_agent.scrub import Scrubber
from plimsoll_agent.transactions import Transactions
from plimsoll_executor.base import Outcome


async def test_the_load_ends_when_its_results_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def send(_: Any) -> None:
        return None

    def broken(*_: Any) -> Any:
        raise ValueError("not to be read")

    async def until_stopped(_: Any, stop: asyncio.Event, __: Any) -> Outcome:
        await asyncio.wait_for(stop.wait(), timeout=10)
        return Outcome.COMPLETED

    (tmp_path / agent.RESULTS_NAME).write_text("whatever\n")
    monkeypatch.setattr(agent, "OUTPUT", tmp_path)
    monkeypatch.setattr(agent, "execute", until_stopped)
    monkeypatch.setattr(JtlReader, "feed", broken)
    monkeypatch.setenv("PLIMSOLL_RUN_ID", "run")
    monkeypatch.setenv("PLIMSOLL_ORDINAL", "0")
    link = SimpleNamespace(stop=asyncio.Event(), clock=Clock(), send=send, report=send)
    registered = {"durationSeconds": 3600, "assignedUsers": 1, "rampUpSeconds": 0}
    with pytest.raises(agent.ResultsUnread):
        await agent._generate(
            cast(Any, link),
            registered,
            tmp_path / "plan.jmx",
            {},
            Scrubber({}, known=[]),
            Transactions(["Buy"]),
        )
    assert link.stop.is_set()
