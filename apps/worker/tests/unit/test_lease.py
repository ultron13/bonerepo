"""One run has one worker at a time.

The lease says who. It lapses by itself, so that a worker that died does not keep its runs,
and that is also how it can be lost by a worker that did not.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import cast

import pytest

import plimsoll_worker.__main__ as worker
from plimsoll_api.messaging import RedisStreamBus

LASTS = 0.6


class Broker:
    """The one key, with the rule that Redis applies to it."""

    def __init__(self) -> None:
        self.holder: str | None = None
        self.lapses = 0.0
        self.asked = 0
        self.fails: Callable[[int], bool] = lambda asked: False
        self.silent = False
        self.release_fails = False

    def held_by(self) -> str | None:
        return self.holder if asyncio.get_running_loop().time() < self.lapses else None

    async def lease(self, key: str, holder: str, seconds: float) -> bool:
        self.asked += 1
        if self.fails(self.asked):
            raise ConnectionError("no answer")
        if self.silent and self.asked > 1:
            await asyncio.sleep(3600)
        if self.held_by() not in (None, holder):
            return False
        self.holder, self.lapses = holder, asyncio.get_running_loop().time() + seconds
        return True

    async def release(self, key: str, holder: str) -> None:
        if self.release_fails:
            raise ConnectionError("no answer")
        if self.holder == holder:
            self.holder = None


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch) -> Broker:
    monkeypatch.setattr(worker, "LEASE_SECONDS", LASTS)
    return Broker()


async def _work(broker: Broker, work: Callable[[], Awaitable[bool]]) -> bool:
    return await worker._with_lease(cast(RedisStreamBus, broker), uuid.uuid4(), "first", work)


async def test_one_answer_that_does_not_come_loses_nothing(broker: Broker) -> None:
    """It used to end the renewing, and a second worker had the run while the first was
    still at it."""
    broker.fails = lambda asked: asked == 2

    async def work() -> bool:
        for _ in range(30):
            await asyncio.sleep(LASTS / 10)
            assert broker.held_by() == "first"
        return True

    assert await _work(broker, work)
    assert broker.held_by() is None


class Long:
    """Work that takes for ever, and says when it was stopped."""

    stopped_at: float | None = None

    async def __call__(self) -> bool:
        try:
            await asyncio.sleep(3600)
        finally:
            self.stopped_at = asyncio.get_running_loop().time()
        return True


async def test_it_stops_when_another_worker_has_the_run(broker: Broker) -> None:
    long = Long()
    first = asyncio.create_task(_work(broker, long))
    await asyncio.sleep(LASTS / 10)
    broker.holder = "second"
    with pytest.raises(worker.LeaseLost, match="another worker has it"):
        await first
    assert long.stopped_at is not None
    # And does not take away what is not its own.
    assert broker.holder == "second"


@pytest.mark.parametrize("silent", [False, True])
async def test_it_stops_before_another_worker_can_have_the_run(
    broker: Broker, silent: bool
) -> None:
    """Whether the broker answers with an error or not at all."""
    broker.silent = silent
    broker.fails = lambda asked: asked > 1 and not silent
    long = Long()
    with pytest.raises(worker.LeaseLost, match="before it lapsed"):
        await _work(broker, long)
    assert long.stopped_at is not None
    # The broker counts from a moment after the question, so ours ends first.
    assert long.stopped_at <= broker.lapses + 0.05


async def test_what_the_work_came_to_is_what_counts(broker: Broker) -> None:
    broker.release_fails = True

    async def done() -> bool:
        return True

    assert await _work(broker, done)

    broker.holder = None

    async def broken() -> bool:
        raise ValueError("what went wrong")

    with pytest.raises(ValueError, match="what went wrong"):
        await _work(broker, broken)


async def test_nothing_begins_while_another_worker_has_it(broker: Broker) -> None:
    await broker.lease("", "second", 60)

    async def never() -> bool:
        raise AssertionError("it began")

    assert not await _work(broker, never)


async def test_a_worker_that_stops_stops_its_work(broker: Broker) -> None:
    long = Long()
    first = asyncio.create_task(_work(broker, long))
    await asyncio.sleep(LASTS / 10)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    assert long.stopped_at is not None
    assert broker.held_by() is None
