"""A worker that lets go of a run while it makes its generators, and the one that goes on."""

import asyncio
import contextlib
import threading
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from docker.errors import APIError, NotFound

from plimsoll_api.repositories import runs
from plimsoll_contracts.runs import RunStatus
from plimsoll_worker import __main__ as worker
from plimsoll_worker.runtime.base import GeneratorSpec
from plimsoll_worker.runtime.docker import DockerRuntime, _stands

RUN = uuid.uuid4()


def _refused(status: int) -> APIError:
    return APIError("no", response=SimpleNamespace(status_code=status, url="", reason=""))  # type: ignore[arg-type]


class Docker:
    """As much of it as makes a container, which takes until `free` is set."""

    def __init__(self) -> None:
        self.there: dict[str, Any] = {}
        self.free = threading.Event()
        self.free.set()
        self.asked = threading.Event()
        self.does_not_start = False
        self.containers = self

    def run(self, _: str, *, name: str, labels: dict[str, str], **__: Any) -> Any:
        self.asked.set()
        assert self.free.wait(10)
        if name in self.there:
            raise _refused(409)
        made = SimpleNamespace(id=name, labels=labels, remove=lambda **_: self.there.pop(name))
        self.there[name] = made
        if self.does_not_start:
            raise _refused(500)
        return made

    def get(self, name: str) -> Any:
        if name not in self.there:
            raise NotFound("no such container")
        return self.there[name]

    def list(self, *, filters: dict[str, str], **__: Any) -> list[Any]:
        key, _, value = filters["label"].partition("=")
        return [one for one in self.there.values() if one.labels.get(key) == value]


def _runtime(docker: Docker) -> DockerRuntime:
    runtime = DockerRuntime.__new__(DockerRuntime)
    object.__setattr__(runtime, "_client", docker)
    return runtime


def _specs(count: int = 1) -> list[GeneratorSpec]:
    return [
        GeneratorSpec(run_id=RUN, ordinal=ordinal, image="generator", network="", environment={})
        for ordinal in range(count)
    ]


async def test_it_has_not_stopped_before_docker_has_answered() -> None:
    """The thread went on, and made the container after another worker had looked."""
    docker = Docker()
    docker.free.clear()
    making = asyncio.create_task(_runtime(docker).provision(_specs(3)))
    await asyncio.to_thread(docker.asked.wait, 10)
    making.cancel()
    done, _ = await asyncio.wait({making}, timeout=0.1)
    assert not done
    docker.free.set()
    with pytest.raises(asyncio.CancelledError):
        await making
    # The one that was asked for, for the next worker to find. No other was begun.
    assert len(docker.there) == 1


async def test_one_that_is_told_twice_does_not_wait_for_ever() -> None:
    docker = Docker()
    docker.free.clear()
    making = asyncio.create_task(_runtime(docker).provision(_specs()))
    await asyncio.to_thread(docker.asked.wait, 10)
    making.cancel()
    await asyncio.sleep(0.05)
    making.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(making, timeout=2)
    docker.free.set()


async def test_one_that_does_not_start_does_not_keep_the_name() -> None:
    docker = Docker()
    docker.does_not_start = True
    with pytest.raises(APIError):
        await _runtime(docker).provision(_specs())
    assert docker.there == {}


async def test_somebody_elses_is_left_where_it_is() -> None:
    docker = Docker()
    runtime = _runtime(docker)
    [first] = await runtime.provision(_specs())
    with pytest.raises(APIError):
        await runtime.provision(_specs())
    assert list(docker.there) == [first.external_ref]


async def test_a_run_goes_on_with_what_was_made_meanwhile(monkeypatch: pytest.MonkeyPatch) -> None:
    """The name was taken between looking and making, and the run failed: "The generators
    could not be created."
    """
    docker = Docker()
    runtime = _runtime(docker)
    run = SimpleNamespace(
        id=RUN,
        status=RunStatus.QUEUED,
        degraded=False,
        summary=None,
        started_at=None,
        status_changed_at=datetime.now(UTC),
        configuration_snapshot={"workload": {"durationSeconds": 60}, "pool": {}},
    )
    generators = [
        SimpleNamespace(
            ordinal=ordinal,
            external_ref=None,
            assigned_users=1,
            status="PENDING",
            last_heartbeat=None,
            detail=None,
        )
        for ordinal in (0, 1)
    ]

    @contextlib.asynccontextmanager
    async def session(*_: Any) -> AsyncIterator[None]:
        yield

    async def attach(_: Any, __: Any, ordinal: int, reference: str) -> None:
        generators[ordinal].external_ref = reference

    async def transition(*_: Any, **how: Any) -> Any:
        if run.status not in how["expected"]:
            return None
        run.status = how["to"]
        return run

    async def conclude(*_: Any, **how: Any) -> Any:
        raise AssertionError(how["summary"])

    def give(value: Any) -> Any:
        async def given(*_: Any) -> Any:
            return value

        return given

    monkeypatch.setattr(worker, "session_for_org", session)
    monkeypatch.setattr(worker, "presign_get", lambda *_, **__: "https://store.example/plan")
    for name, stand_in in {
        "get": give(run),
        "generators_for": give(generators),
        "attach_external_ref": attach,
        "transition": transition,
        "conclude": conclude,
    }.items():
        monkeypatch.setattr(runs, name, stand_in)
    orchestrator = worker.Orchestrator()
    monkeypatch.setattr(orchestrator, "_runtime_for", give(runtime))
    monkeypatch.setattr(orchestrator, "_pool_settings", give(("generator", {})))

    async def stage(*_: Any) -> Any:
        # Between looking and making, the worker before gets its last one.
        if not docker.there:
            await runtime.provision(_specs())
        return SimpleNamespace(key="plan", sha256="0" * 64)

    monkeypatch.setattr(orchestrator, "_stage", stage)
    with pytest.raises(APIError):
        await orchestrator.reconcile(RUN, uuid.uuid4())
    assert run.status == RunStatus.ALLOCATING
    assert generators[0].external_ref is not None
    assert not await orchestrator.reconcile(RUN, uuid.uuid4())
    assert run.status == RunStatus.STARTING
    assert len(docker.there) == 2


@pytest.mark.parametrize(
    ("status", "asked", "said", "stays"),
    [
        ("running", "the same", "guarding", True),
        ("exited", "the same", "guarding", False),
        ("running", "another", "guarding", False),
        # It never got as far as making a rule.
        ("running", "the same", "", False),
    ],
)
def test_a_guard_that_stands_is_left_alone(status: str, asked: str, said: str, stays: bool) -> None:
    """A new one would not know the addresses that a name has stopped giving."""
    guard = SimpleNamespace(
        status=status,
        attrs={"Config": {"Env": ["PATH=/bin", f"PLIMSOLL_GUARD={asked}"]}},
        logs=lambda: f"{said}\n".encode(),
    )
    assert _stands(guard, "the same") is stays
