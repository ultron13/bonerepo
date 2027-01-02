"""A run ends also when what it ran on does not answer."""

import contextlib
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import OperationalError

from plimsoll_api.repositories import runs
from plimsoll_contracts.agent import Command
from plimsoll_contracts.runs import RunStatus
from plimsoll_worker import __main__ as worker
from plimsoll_worker.bundle import StoreAway


class Runtime:
    """Docker, or a cluster. Away until somebody says otherwise."""

    def __init__(self) -> None:
        self.answers = False
        self.asked = 0
        # What it has, whether or not anybody wrote it down.
        self.there: list[Any] = []
        self.removed: list[Any] = []

    async def teardown(self, handles: list[Any]) -> None:
        self.asked += 1
        if not self.answers:
            raise ConnectionError("no answer")
        self.removed += [handle.external_ref for handle in handles]

    async def find_by_run(self, run_id: uuid.UUID) -> list[Any]:
        if not self.answers:
            raise ConnectionError("no answer")
        return self.there


class Stored:
    """One run and its one generator, as the database has them."""

    def __init__(self, status: str, age: timedelta, generator: str = "PENDING") -> None:
        self.run = SimpleNamespace(
            id=uuid.uuid4(),
            status=status,
            degraded=False,
            summary=None,
            started_at=None,
            status_changed_at=datetime.now(UTC) - age,
            configuration_snapshot={
                "workload": {"durationSeconds": 60},
                "pool": {"runtime": "docker", "image": "generator"},
            },
        )
        self.generator = SimpleNamespace(
            ordinal=0,
            external_ref=None if generator == "PENDING" else "made",
            assigned_users=1,
            status=generator,
            last_heartbeat=datetime.now(UTC),
            detail=None,
        )

    async def get(self, *_: Any) -> Any:
        return SimpleNamespace(**vars(self.run))

    async def generators_for(self, *_: Any) -> list[Any]:
        return [self.generator]

    async def transition(self, *_: Any, **how: Any) -> Any:
        if self.run.status not in how["expected"]:
            return None
        if self.run.status != how["to"]:
            self.run.status_changed_at = datetime.now(UTC)
        self.run.status = how["to"]
        return self.run

    async def conclude(self, *_: Any, **how: Any) -> Any:
        if self.run.status not in how["expected"]:
            return None
        self.run.status, self.run.summary = how["to"], how["summary"]
        self.run.status_changed_at = datetime.now(UTC)
        return self.run


@pytest.fixture
def runtime(monkeypatch: pytest.MonkeyPatch) -> Runtime:
    @contextlib.asynccontextmanager
    async def session(*_: Any) -> AsyncIterator[None]:
        yield

    async def nothing(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(worker, "session_for_org", session)
    monkeypatch.setattr(worker, "announce_run", nothing)
    monkeypatch.setattr(worker, "get_bus", lambda: None)
    monkeypatch.setattr(worker, "REMOVE_AGAIN_SECONDS", 0)
    return Runtime()


def _begin(
    monkeypatch: pytest.MonkeyPatch, stored: Stored, runtime: Runtime | None
) -> worker.Orchestrator:
    for name in ("get", "generators_for", "transition", "conclude"):
        monkeypatch.setattr(runs, name, getattr(stored, name))
    orchestrator = worker.Orchestrator()
    if runtime is not None:
        orchestrator._runtimes["docker"] = runtime
    return orchestrator


async def test_one_that_cannot_be_made_ends_and_says_where_to_look(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    """It stayed ALLOCATING, and counted against the limits, until somebody cancelled it."""
    stored = Stored(RunStatus.ALLOCATING, timedelta(minutes=11))
    orchestrator = _begin(monkeypatch, stored, runtime)
    assert not await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert stored.run.status == RunStatus.FAILED
    assert "could not be created in time" in stored.run.summary["reason"]
    assert worker.OUT_OF_REACH in stored.run.summary["reason"]


async def test_a_pool_for_what_this_installation_does_not_have(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    def absent() -> Any:
        raise RuntimeError("no such socket")

    monkeypatch.setitem(worker.RUNTIMES, "docker", absent)
    stored = Stored(RunStatus.ALLOCATING, timedelta(minutes=11))
    await _begin(monkeypatch, stored, None).reconcile(stored.run.id, uuid.uuid4())
    assert stored.run.status == RunStatus.FAILED


async def test_its_generators_are_removed_when_it_answers_again(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    """The message is kept until then, so that a worker that is replaced does not forget."""
    stored = Stored(RunStatus.RUNNING, timedelta(minutes=1), "LOST")
    orchestrator = _begin(monkeypatch, stored, runtime)
    for _ in range(3):
        assert not await orchestrator.reconcile(stored.run.id, uuid.uuid4())
        assert stored.run.status == RunStatus.FAILED
    runtime.answers = True
    assert await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert runtime.asked == 4


async def test_it_is_not_asked_on_every_tick_nor_for_ever(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    monkeypatch.setattr(worker, "REMOVE_AGAIN_SECONDS", 60)
    stored = Stored(RunStatus.CANCELLED, timedelta(minutes=1), "RUNNING")
    orchestrator = _begin(monkeypatch, stored, runtime)
    for _ in range(5):
        assert not await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert runtime.asked == 1

    stored = Stored(RunStatus.CANCELLED, worker.REMOVE_FOR, "RUNNING")
    orchestrator = _begin(monkeypatch, stored, runtime)
    assert await orchestrator.reconcile(stored.run.id, uuid.uuid4())


async def test_one_that_is_done_gets_its_verdict_all_the_same(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    class Bus:
        async def count(self, key: str) -> int:
            return worker.JUDGING_ATTEMPTS + 1

    async def none_missing(*_: Any) -> int:
        return 0

    monkeypatch.setattr(worker, "get_bus", Bus)
    monkeypatch.setattr(worker, "DISK_INTERVAL_SECONDS", 0)
    stored = Stored(RunStatus.STOPPING, timedelta(minutes=1), "COMPLETED")
    orchestrator = _begin(monkeypatch, stored, runtime)
    monkeypatch.setattr(orchestrator, "_still_missing", none_missing)
    assert not await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert stored.run.status == RunStatus.COMPLETED


@pytest.mark.parametrize(("age", "ends"), [(1, False), (6, True)])
async def test_one_whose_limits_are_refused_is_not_ready_for_ever(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime, age: int, ends: bool
) -> None:
    """With every generator ready it asked again on each tick, and sent nothing."""

    async def refused(*_: Any) -> None:
        raise ConnectionError("422 Unprocessable")

    runtime.answers = True
    stored = Stored(RunStatus.STARTING, timedelta(minutes=age), "READY")
    orchestrator = _begin(monkeypatch, stored, runtime)
    monkeypatch.setattr(orchestrator, "_limit_egress", refused)
    if ends:
        assert await orchestrator.reconcile(stored.run.id, uuid.uuid4())
        assert stored.run.summary["reason"] == worker.NO_LIMITS
    else:
        with pytest.raises(ConnectionError):
            await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert stored.run.status == (RunStatus.FAILED if ends else RunStatus.STARTING)


async def test_a_worker_that_was_away_still_starts_what_it_finds_ready(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    told = []

    async def done(*how: Any) -> None:
        told.append(how[2:])

    stored = Stored(RunStatus.STARTING, timedelta(minutes=30), "READY")
    orchestrator = _begin(monkeypatch, stored, runtime)
    monkeypatch.setattr(orchestrator, "_limit_egress", done)
    monkeypatch.setattr(orchestrator, "_command", done)
    await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert (RunStatus.RUNNING, Command.START) in told


async def test_what_nobody_wrote_down_is_removed_as_well(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime
) -> None:
    """A worker died while it made them, and the run was cancelled. They stayed for hours."""
    runtime.answers = True
    runtime.there = [
        SimpleNamespace(ordinal=0, external_ref="made"),
        SimpleNamespace(ordinal=1, external_ref="never written down"),
    ]
    stored = Stored(RunStatus.CANCELLED, timedelta(seconds=5), "RUNNING")
    assert await _begin(monkeypatch, stored, runtime).reconcile(stored.run.id, uuid.uuid4())
    assert runtime.removed == ["made", "never written down"]


@pytest.mark.parametrize(
    ("was_away", "since_back", "ends"), [(True, 0, False), (True, 61, True), (False, 0, True)]
)
async def test_what_nobody_could_write_down_is_no_silence(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime, was_away: bool, since_back: int, ends: bool
) -> None:
    """The database was away for a minute, and with it every heartbeat. The generators were
    sending all the time, and were given up as soon as it was back."""
    runtime.answers = True
    stored = Stored(RunStatus.RUNNING, timedelta(minutes=5), "RUNNING")
    stored.run.started_at = datetime.now(UTC)
    stored.generator.last_heartbeat = datetime.now(UTC) - timedelta(seconds=65)
    orchestrator = _begin(monkeypatch, stored, runtime)
    lost = []

    async def mark(*how: Any) -> None:
        lost.append(how)

    async def nothing(*_: Any) -> None:
        return None

    for name in ("_target_failing", "_limit_egress", "_chart", "_hold_the_disk"):
        monkeypatch.setattr(orchestrator, name, nothing)
    monkeypatch.setattr(orchestrator, "_mark_lost", mark)
    if was_away:

        async def gone(*_: Any) -> Any:
            raise OperationalError("SELECT", {}, ConnectionError("no answer"))

        monkeypatch.setattr(runs, "get", gone)
        with pytest.raises(OperationalError):
            await orchestrator.reconcile(stored.run.id, uuid.uuid4())
        monkeypatch.setattr(runs, "get", stored.get)
        await orchestrator.reconcile(stored.run.id, uuid.uuid4())
        assert not lost
        assert orchestrator._database_back is not None
        orchestrator._database_back -= timedelta(seconds=since_back)
    await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert bool(lost) is ends


@pytest.mark.parametrize(
    ("fault", "said"),
    [(StoreAway(), "could not be stored"), (ConnectionError(), "could not be fetched")],
)
async def test_it_says_whether_the_plan_or_the_store_was_out_of_reach(
    monkeypatch: pytest.MonkeyPatch, runtime: Runtime, fault: Exception, said: str
) -> None:
    async def failed(*_: Any) -> Any:
        raise fault

    runtime.answers = True
    stored = Stored(RunStatus.QUEUED, timedelta(seconds=1))
    orchestrator = _begin(monkeypatch, stored, runtime)
    monkeypatch.setattr(orchestrator, "_stage", failed)
    with pytest.raises(type(fault)):
        await orchestrator.reconcile(stored.run.id, uuid.uuid4())
    assert said in stored.run.summary["reason"]
