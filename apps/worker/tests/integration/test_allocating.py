"""A run whose generators cannot be made, with the database as it is.

A stand-in for the database once agreed with the worker that the time of a status stays. The
statement wrote it again at each try, so the limit that counts from it never came.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

import plimsoll_worker.__main__ as worker
from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import runs

from .test_timelines import Made, made  # noqa: F401 - a fixture

pytestmark = pytest.mark.integration


async def _run(of: Made) -> Any:
    async with session_for_org(of.org, EVERYTHING) as session:
        return await runs.get(session, of.run)


def _absent() -> Any:
    raise RuntimeError("no cluster here")


@pytest.fixture
def waiting(made: Made, monkeypatch: pytest.MonkeyPatch) -> Any:  # noqa: F811
    monkeypatch.setitem(worker.RUNTIMES, "kubernetes", _absent)
    made.do(
        "INSERT INTO generator_pools (id, organization_id, name, runtime, config, "
        "  max_generators, max_vus_per_generator) "
        "VALUES (:run, :org, 'p', 'kubernetes', '{}', 1, 100)"
    )
    made.do(
        "INSERT INTO run_generators (id, organization_id, project_id, run_id, pool_id, ordinal, "
        "  assigned_users, status) "
        "SELECT gen_random_uuid(), :org, project_id, :run, :run, 0, 1, 'PENDING' "
        "FROM test_runs WHERE id = :run"
    )
    made.do(
        "UPDATE test_runs SET status = 'QUEUED', configuration_snapshot = configuration_snapshot "
        """  || '{"pool": {"runtime": "kubernetes", "image": "generator"}}' WHERE id = :run"""
    )
    yield made
    made.do("DELETE FROM run_generators WHERE run_id = :run")
    made.do("DELETE FROM generator_pools WHERE id = :run")


async def test_trying_again_does_not_put_the_limit_off(waiting: Made) -> None:
    orchestrator = worker.Orchestrator()
    entered = set()
    for _ in range(3):
        with pytest.raises(RuntimeError):
            await orchestrator.reconcile(waiting.run, waiting.org)
        run = await _run(waiting)
        assert run.status == "ALLOCATING"
        entered.add(run.status_changed_at)
    assert len(entered) == 1

    # Nine minutes of trying, and one more try. Then two minutes later.
    for minutes, expected in ((9, "ALLOCATING"), (11, "FAILED")):
        waiting.do(
            "UPDATE test_runs SET status_changed_at = :at WHERE id = :run",
            at=datetime.now(UTC) - timedelta(minutes=minutes),
        )
        if expected == "ALLOCATING":
            with pytest.raises(RuntimeError):
                await orchestrator.reconcile(waiting.run, waiting.org)
        else:
            await orchestrator.reconcile(waiting.run, waiting.org)
        run = await _run(waiting)
        assert run.status == expected
    assert "could not be created in time" in run.summary["reason"]
    assert worker.OUT_OF_REACH in run.summary["reason"]


async def test_a_change_is_a_new_time(waiting: Made) -> None:
    async with session_for_org(waiting.org, EVERYTHING) as session:
        before = await runs.get(session, uuid.UUID(str(waiting.run)))
        assert before is not None
        moved = await runs.transition(session, waiting.run, expected=["QUEUED"], to="ALLOCATING")
        assert moved is not None and moved.status_changed_at > before.status_changed_at
