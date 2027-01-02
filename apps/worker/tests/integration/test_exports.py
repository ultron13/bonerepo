"""Results reach a destination once each, whoever was away in between."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.exporting import influx
from plimsoll_api.repositories import destinations as repo
from plimsoll_contracts.metrics import new_sketch, to_bytes
from plimsoll_worker import exports

pytestmark = pytest.mark.integration

OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)


class Row:
    """One organisation with a run and a destination, written directly."""

    def __init__(self) -> None:
        self.org, self.run, self.destination = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.engine = sa.create_engine(OWNER_URL)

    def do(self, statement: str, **values: Any) -> Any:
        with self.engine.begin() as connection:
            connection.execute(
                sa.text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(self.org)}
            )
            done = connection.execute(
                sa.text(statement),
                {"org": self.org, "run": self.run, "destination": self.destination, **values},
            )
            return done.all() if done.returns_rows else None

    def window(self, ago: str) -> None:
        sketch = new_sketch()
        sketch.record_value(10)
        self.do(
            "INSERT INTO performance_metrics (time, organization_id, run_id, metric_name, "
            "metric_kind, entity_type, entity_id, sketch, tags) VALUES "
            "(now() - CAST(:ago AS interval), :org, :run, 'transaction.duration', 'histogram', "
            "'transaction', 'Pay', :sketch, CAST(:tags AS jsonb))",
            ago=ago,
            sketch=to_bytes(sketch),
            tags='{"count":1,"errorCount":0,"total":10,"min":10,"max":10}',
        )

    def due_now(self) -> None:
        self.do("UPDATE result_exports SET due_at = now()")


@pytest.fixture
def row() -> Iterator[Row]:
    row = Row()
    slug, project, test = f"export-{row.org.hex[:8]}", uuid.uuid4(), uuid.uuid4()
    row.do("INSERT INTO organizations (id, name, slug) VALUES (:org, :slug, :slug)", slug=slug)
    row.do(
        "INSERT INTO projects (id, organization_id, name, project_key) "
        "VALUES (:project, :org, 'Shop', 'SHOP')",
        project=project,
    )
    row.do(
        "INSERT INTO performance_tests (id, organization_id, project_id, name, configuration) "
        "VALUES (:test, :org, :project, 'Checkout', '{}')",
        test=test,
        project=project,
    )
    row.do(
        "INSERT INTO result_destinations (id, organization_id, name, kind, url, created_at) "
        "VALUES (:destination, :org, 'x', 'influxdb', 'https://influx.test/write?db=a', "
        "now() - interval '1 hour')"
    )
    # With its export, not due, in the one statement. The stack's own worker looks for
    # new runs every few seconds, and would now and then have taken this one first.
    row.do(
        "WITH run AS (INSERT INTO test_runs (id, organization_id, project_id, "
        "performance_test_id, run_number, "
        "status, trigger_source, configuration_snapshot, started_at, created_at) VALUES "
        "(:run, :org, :project, :test, 7, 'RUNNING', 'API', '{}', now() - interval '10 minutes', "
        "now() - interval '11 minutes') RETURNING id, organization_id) "
        "INSERT INTO result_exports (destination_id, run_id, organization_id, due_at) "
        "SELECT :destination, id, organization_id, 'infinity' FROM run",
        project=project,
        test=test,
    )
    yield row
    row.do("DELETE FROM test_runs")
    row.do("DELETE FROM performance_metrics")
    for table in ("performance_tests", "projects", "organizations"):
        row.do(f"DELETE FROM {table}")  # noqa: S608
    row.engine.dispose()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """What each request to a receiver held."""
    requests: list[list[str]] = []

    async def send(url: str, token: str | None, lines: list[str], **_: Any) -> None:
        requests.append(list(lines))

    monkeypatch.setattr(influx, "send", send)
    return requests


def _overall(requests: list[list[str]]) -> int:
    return sum("transaction=all" in line for lines in requests for line in lines)


async def _round(row: Row) -> None:
    """This row's turn, however many others are due."""
    # In one transaction. Between two, the stack's own worker can see it as due and take it.
    async with session_for_org(row.org, EVERYTHING) as session:
        await session.execute(sa.text("UPDATE result_exports SET due_at = now()"))
        due = await repo.claim(session, limit=1000, hold_seconds=5)
    for item in due:
        if item.run_id == row.run:
            await exports._export(item.organization_id, item.destination_id, item.run_id)


async def test_each_window_is_sent_once_and_all_of_it_again_at_the_end(
    row: Row, sent: list[list[str]]
) -> None:
    row.window("9 minutes")
    row.window("1 minute")
    row.window("1 second")
    await _round(row)
    assert _overall(sent) == 2, "the last is still being written"
    assert any('text="Run 7 started."' in line for lines in sent for line in lines)

    sent.clear()
    await _round(row)
    assert _overall(sent) == 0

    # One that came late, and the end.
    row.window("5 minutes")
    row.do(
        "UPDATE test_runs SET status = 'COMPLETED', sla_result = 'PASS', "
        "ended_at = now() - interval '31 seconds'"
    )
    sent.clear()
    await _round(row)
    assert _overall(sent) == 4
    assert any('text="Run 7 ended: COMPLETED, PASS."' in line for lines in sent for line in lines)

    sent.clear()
    await _round(row)
    assert not sent, "finished"


async def test_a_receiver_that_was_away_is_caught_up_with(
    row: Row, monkeypatch: pytest.MonkeyPatch, sent: list[list[str]]
) -> None:
    works = influx.send

    async def refuses(*_: Any, **__: Any) -> None:
        raise influx.ExportFailed("It could not be reached.")

    row.window("9 minutes")
    monkeypatch.setattr(influx, "send", refuses)
    await _round(row)
    [state] = row.do("SELECT last_error, last_sent_at FROM result_destinations")
    assert (state.last_error, state.last_sent_at) == ("It could not be reached.", None)
    [progress] = row.do("SELECT attempts, due_at > now() + interval '5 seconds' AS later, "
                        "sent_through FROM result_exports")  # fmt: skip
    assert (progress.attempts, progress.later, progress.sent_through) == (1, True, None)

    monkeypatch.setattr(influx, "send", works)
    row.window("8 minutes")
    await _round(row)
    assert _overall(sent) == 2
    [state] = row.do("SELECT last_error, last_sent_at FROM result_destinations")
    assert state.last_error is None
    assert state.last_sent_at is not None


async def test_two_workers_do_not_take_the_same_one(row: Row) -> None:
    async with session_for_org(None, EVERYTHING) as session:
        await repo.claim(session, limit=1000, hold_seconds=1)
    # The stack's worker is a third, and now and then the one that gets it.
    for _ in range(5):
        row.due_now()
        async with (
            session_for_org(None, EVERYTHING) as one,
            session_for_org(None, EVERYTHING) as other,
        ):
            first = await repo.claim(one, limit=1000, hold_seconds=60)
            second = await repo.claim(other, limit=1000, hold_seconds=60)
        taken = [item.run_id for item in [*first, *second] if item.run_id == row.run]
        assert len(taken) <= 1
        if taken:
            break
    assert taken == [row.run]


async def test_a_run_from_before_the_destination_is_not_sent(row: Row) -> None:
    row.do("UPDATE test_runs SET created_at = now() - interval '2 hours'")
    row.do("DELETE FROM result_exports")
    async with session_for_org(None, EVERYTHING) as session:
        due = await repo.claim(session, limit=1000, hold_seconds=1)
    assert row.run not in {item.run_id for item in due}


def test_a_window_has_time_to_be_completed() -> None:
    """An agent holds a window back for late samples before it is sent at all."""
    assert exports.SETTLED_AFTER >= timedelta(seconds=10)


async def test_one_that_is_put_back_keeps_what_was_known(row: Row) -> None:
    async with session_for_org(row.org, EVERYTHING) as session:
        await repo.advance(session, row.destination, row.run, due_in=0, attempts=3)
        await repo.put_back(session, row.destination, row.run, due_in=60)
    kept = row.do("SELECT attempts, due_at > now() + interval '30 seconds' FROM result_exports")
    assert kept == [(3, True)]
