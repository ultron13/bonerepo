"""What is slow or broken somewhere keeps nobody else waiting."""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.repositories import destinations
from plimsoll_worker import __main__ as worker
from plimsoll_worker import exports, notifications, verdicts
from plimsoll_worker.apart import Working


@contextlib.asynccontextmanager
async def _session(*_: Any) -> AsyncIterator[None]:
    yield


@pytest.mark.parametrize(
    ("module", "due", "send"),
    [
        (exports, exports.export_due, "_export"),
        (notifications, notifications.notify_due, "_tell"),
        (verdicts, verdicts.tell_due, "_tell"),
    ],
)
async def test_one_that_hangs_holds_nobody_else_up(
    monkeypatch: pytest.MonkeyPatch,
    module: Any,
    due: Callable[[Working], Awaitable[int]],
    send: str,
) -> None:
    """One chat of one organisation took ten seconds to fail, for each of its runs, and the
    messages of every other organisation stood behind it."""
    slow, other = uuid.uuid4(), uuid.uuid4()
    rounds = [[slow], [other]]
    told = asyncio.Event()

    async def claim(*_: Any, **__: Any) -> list[Any]:
        ids = {"channel_id": uuid.uuid4(), "destination_id": uuid.uuid4(), "run_id": uuid.uuid4()}
        found = rounds.pop(0) if rounds else []
        return [SimpleNamespace(organization_id=org, attempts=1, **ids) for org in found]

    async def sending(org_id: uuid.UUID, *_: Any) -> None:
        if org_id == slow:
            await asyncio.Event().wait()
        told.set()

    monkeypatch.setattr(module, "session_for_org", _session)
    monkeypatch.setattr(module.repo, "claim", claim)
    monkeypatch.setattr(module, send, sending)
    monkeypatch.setattr(worker, "SHUTDOWN_GRACE_SECONDS", 5)
    stopping = asyncio.Event()
    loop = asyncio.create_task(worker._apart("test", stopping, due, every=0.01))
    await asyncio.wait_for(told.wait(), timeout=5)
    stopping.set()
    await asyncio.wait_for(loop, timeout=5)


async def test_a_slow_destination_does_not_get_every_place(monkeypatch: pytest.MonkeyPatch) -> None:
    slow, other = uuid.uuid4(), uuid.uuid4()
    begun: list[uuid.UUID] = []
    back: list[uuid.UUID] = []

    async def claim(*_: Any, limit: int, **__: Any) -> list[Any]:
        return [
            SimpleNamespace(organization_id=to, destination_id=to, run_id=uuid.uuid4())
            for to in [slow] * 5 + [other]
        ][:limit]

    async def hang(_: uuid.UUID, destination_id: uuid.UUID, __: uuid.UUID) -> None:
        begun.append(destination_id)
        await asyncio.Event().wait()

    async def put_back(_: Any, destination_id: uuid.UUID, *__: Any, **___: Any) -> None:
        back.append(destination_id)

    monkeypatch.setattr(exports, "session_for_org", _session)
    monkeypatch.setattr(destinations, "claim", claim)
    monkeypatch.setattr(destinations, "put_back", put_back)
    monkeypatch.setattr(exports, "_export", hang)
    working: Working = set()
    await exports.export_due(working)
    await asyncio.sleep(0)
    assert begun == [slow, slow, other]
    assert back == [slow] * 3
    for task in working:
        task.cancel()


async def test_what_cannot_be_cleared_keeps_nothing_else(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The store was away, and the measurements of a year stayed where they were."""
    done = []
    stopping = asyncio.Event()

    async def away() -> int:
        raise ConnectionError("the store is away")

    async def rows() -> int:
        done.append("rows")
        stopping.set()
        return 3

    monkeypatch.setattr(worker, "CLEARED", (("files", away), ("rows", rows)))
    monkeypatch.setattr(worker, "RUNTIMES", {})
    orchestrator: Any = None
    await asyncio.wait_for(worker._maintain(orchestrator, stopping), timeout=5)
    assert done == ["rows"]
    assert "clearing files failed" in caplog.text
