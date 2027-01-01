"""The loop that gives a run its next step, and a broker that is gone for a moment."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

import plimsoll_worker.__main__ as worker
from plimsoll_api.messaging import Delivery
from plimsoll_api.repositories import runs


class Broker:
    """One message, and a lease that keeps to the rule that Redis applies."""

    def __init__(self, run_id: uuid.UUID) -> None:
        self.messages = [
            Delivery(
                stream="runs",
                id="1",
                payload={"runId": str(run_id), "organizationId": str(uuid.uuid4())},
            )
        ]
        self.holder: str | None = None
        self.reads = 0
        self.fails_at: set[int] = set()
        self.acknowledged: list[str] = []
        self.groups = 0

    async def ensure_group(self, *_: Any) -> None:
        self.groups += 1

    async def read(self, *_: Any, **__: Any) -> list[Delivery]:
        self.reads += 1
        await asyncio.sleep(0)
        if self.reads in self.fails_at:
            raise ConnectionError("gone for a moment")
        given, self.messages = self.messages, []
        return given

    async def reclaim_stale(self, *_: Any, **__: Any) -> list[Delivery]:
        return []

    async def acknowledge(self, _: str, __: str, delivery: Delivery) -> None:
        self.acknowledged.append(delivery.id)

    async def lease(self, _: str, holder: str, __: int) -> bool:
        if self.holder not in (None, holder):
            return False
        self.holder = holder
        return True

    async def release(self, _: str, holder: str) -> None:
        if self.holder == holder:
            self.holder = None


class Steps:
    """Stands for the orchestrator. Says how many were at the same run at once."""

    def __init__(self, work: Callable[[], Awaitable[bool]]) -> None:
        self.begun = self.now = self.most = 0
        self.ended = 0
        self._work = work

    async def reconcile(self, *_: Any) -> bool:
        self.begun += 1
        self.now += 1
        self.most = max(self.most, self.now)
        try:
            return await self._work()
        finally:
            self.now -= 1
            self.ended += 1


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.asynccontextmanager
    async def session(*_: Any) -> AsyncIterator[None]:
        yield

    async def unfinished(_: Any) -> list[Any]:
        return []

    monkeypatch.setattr(worker, "session_for_org", session)
    monkeypatch.setattr(runs, "unfinished", unfinished)
    monkeypatch.setattr(worker, "TICK_SECONDS", 0.01)
    monkeypatch.setattr(worker, "BROKER_RETRY_SECONDS", 0.01)
    # How long it waited for its work before it began again beside it.
    monkeypatch.setattr(worker, "SHUTDOWN_GRACE_SECONDS", 5.05)


async def _until(so: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not so():  # noqa: ASYNC110
            await asyncio.sleep(0.01)


def _run(broker: Broker, steps: Steps, stopping: asyncio.Event) -> asyncio.Task[None]:
    return asyncio.create_task(
        worker._reconcile(cast(Any, broker), cast(Any, steps), "worker-here", stopping)
    )


@pytest.mark.parametrize("gone", ["the broker", "the database"])
async def test_a_moment_without_an_answer_does_not_begin_the_run_again(
    monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    """Making many generators takes longer than the moment. The second attempt met the names
    of the first, and the run failed: "The generators could not be created."
    """
    run_id, asked = uuid.uuid4(), 0
    broker, free, stopping = Broker(run_id), asyncio.Event(), asyncio.Event()
    if gone == "the broker":
        broker.fails_at = {3, 4}

    async def unfinished(_: Any) -> list[Any]:
        nonlocal asked
        asked += 1
        if gone == "the database" and asked in (3, 4):
            raise ConnectionError("gone for a moment")
        return [SimpleNamespace(run_id=run_id, organization_id=uuid.uuid4())]

    monkeypatch.setattr(worker, "SWEEP_SECONDS", 0)
    monkeypatch.setattr(runs, "unfinished", unfinished)

    async def slow() -> bool:
        await free.wait()
        return True

    steps = Steps(slow)
    loop = _run(broker, steps, stopping)
    await _until(lambda: broker.reads >= 20)
    assert (steps.begun, steps.most) == (1, 1)
    # Made again each time, because a broker can come back with nothing in it.
    assert broker.groups == 3

    # What it came to is not lost with the loop that began it.
    free.set()
    await _until(lambda: bool(broker.acknowledged))
    stopping.set()
    await loop
    assert broker.acknowledged[0] == "1"


async def test_two_workers_on_one_machine_are_two() -> None:
    """They read under the same name, and the lease took them for one."""
    run_id, stopping = uuid.uuid4(), asyncio.Event()
    first, second = Broker(run_id), Broker(run_id)

    async def slow() -> bool:
        await stopping.wait()
        return True

    one, other = Steps(slow), Steps(slow)
    # The same lease, as with one Redis.
    second.lease, second.release = first.lease, first.release  # type: ignore[method-assign]
    loops = [_run(first, one, stopping)]
    await _until(lambda: one.begun > 0)
    loops.append(_run(second, other, stopping))
    await _until(lambda: second.reads >= 10)
    assert (one.begun, other.begun) == (1, 0)
    stopping.set()
    await asyncio.gather(*loops)


async def test_nothing_is_left_going_when_it_has_stopped() -> None:
    broker, stopping = Broker(uuid.uuid4()), asyncio.Event()

    async def for_ever() -> bool:
        await asyncio.sleep(3600)
        return True

    steps = Steps(for_ever)
    loop = _run(broker, steps, stopping)
    await _until(lambda: steps.begun > 0)
    stopping.set()
    await asyncio.wait_for(loop, timeout=2)
    assert (steps.now, steps.ended) == (0, 1)
    assert broker.acknowledged == []


class Held:
    """A stream with nothing new on it, and much that a worker had not finished."""

    def __init__(self, held: int) -> None:
        self.held = held
        self.stopping = asyncio.Event()
        self.waits: list[int] = []

    async def ensure_group(self, *_: Any) -> None: ...

    async def backlog(self, *_: Any) -> tuple[float, int]:
        return 0.0, self.held

    async def read(self, *_: Any, block_ms: int, **__: Any) -> list[Delivery]:
        self.waits.append(block_ms)
        await asyncio.sleep(0)
        if len(self.waits) == 8:
            self.stopping.set()
        return []

    async def reclaim_stale(self, *_: Any, count: int, **__: Any) -> list[Delivery]:
        taken = min(count, self.held)
        self.held -= taken
        return [Delivery(stream="metrics", id="1", payload={})] * taken


async def test_what_was_left_is_all_taken_back_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    written: list[int] = []

    async def write(_: Any, deliveries: list[Delivery]) -> None:
        written.append(len(deliveries))

    monkeypatch.setattr(worker, "_write_batch", write)
    held = Held(1_203)
    await worker._ingest_metrics(held, "one", held.stopping)  # type: ignore[arg-type]
    assert written == [500, 500, 203]
    # Nobody waits for new ones meanwhile, and everybody does after that.
    assert held.waits == [1, 1, 1] + [worker.METRICS_BLOCK_MS] * 5
