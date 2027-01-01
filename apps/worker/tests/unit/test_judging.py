"""A run that cannot be judged is closed all the same."""

import contextlib
import uuid
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.repositories import runs
from plimsoll_api.services import timeline
from plimsoll_contracts.runs import RunStatus
from plimsoll_worker import __main__ as worker


class Counting:
    """What every worker shares, and outlives them."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def count(self, key: str) -> int:
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]


class Killed(BaseException):
    """The worker is gone, as when it is killed for its memory: nothing after this runs."""


@pytest.fixture
def concluded(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    said: list[dict[str, Any]] = []

    @contextlib.asynccontextmanager
    async def session(*_: Any) -> AsyncIterator[None]:
        yield

    async def conclude(*_: Any, **how: Any) -> object:
        said.append(how)
        return object()

    async def nothing(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(worker, "session_for_org", session)
    monkeypatch.setattr(runs, "conclude", conclude)
    monkeypatch.setattr(worker, "announce_run", nothing)
    return said


@pytest.mark.parametrize("how", [Killed, RuntimeError])
async def test_five_attempts_and_no_more(
    concluded: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, how: type[BaseException]
) -> None:
    shared, tried, drawn = Counting(), [], []
    run: Any = SimpleNamespace(
        id=uuid.uuid4(), degraded=False, summary=None, configuration_snapshot={}
    )

    async def draw(*_: Any, **__: Any) -> None:
        drawn.append(1)

    monkeypatch.setattr(timeline, "finish", draw)

    async def tick() -> bool:
        # Each time another worker, which remembers nothing.
        monkeypatch.setattr(worker, "get_bus", lambda: shared)
        orchestrator = worker.Orchestrator()

        async def judge(*_: Any, **__: Any) -> Any:
            tried.append(1)
            raise how

        async def answer(value: Any) -> Any:
            return value

        monkeypatch.setattr(orchestrator, "_judge", judge)
        monkeypatch.setattr(orchestrator, "_reap", lambda *_: answer((1, True)))
        monkeypatch.setattr(orchestrator, "_still_missing", lambda *_: answer(0))
        view: Any = SimpleNamespace(generators=[SimpleNamespace(assigned_users=1, status="DONE")])
        try:
            return await orchestrator._complete(run, uuid.uuid4(), view)
        except Killed:
            return False

    ticks = 0
    while not await tick():
        ticks += 1
        assert ticks < 10
    assert len(tried) == worker.JUDGING_ATTEMPTS
    [end] = concluded
    assert (end["to"], end["sla_result"]) == (RunStatus.COMPLETED, "FAIL")
    assert end["summary"]["sla"]["detail"] == "The results could not be evaluated."
    # The charts are as much work, and may be what ended it.
    assert len(drawn) == (0 if how is Killed else 1)
