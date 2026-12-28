"""The charts of a run: drawn as it goes on, the same afterwards, and quickly."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.messaging import get_bus
from plimsoll_api.repositories import runs
from plimsoll_api.services import results, timeline
from plimsoll_contracts.metrics import new_sketch, to_bytes
from plimsoll_contracts.results import RunTimeline

pytestmark = pytest.mark.integration

OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)
HOUR = 3600


class Made:
    """A run with its windows, written directly. Its status is one that no worker looks
    for, so the stack's own leaves it alone."""

    def __init__(self) -> None:
        self.org, self.run = uuid.uuid4(), uuid.uuid4()
        self.engine = sa.create_engine(OWNER_URL)
        self.sketch = new_sketch()
        for took in range(1, 200):
            self.sketch.record_value(took)

    def do(self, statement: str, **values: Any) -> Any:
        with self.engine.begin() as connection:
            connection.execute(
                sa.text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(self.org)}
            )
            done = connection.execute(
                sa.text(statement), {"org": self.org, "run": self.run, **values}
            )
            return done.first() if done.returns_rows else None

    def windows(self, first: datetime, last: datetime, transactions: int) -> None:
        self.do(
            "INSERT INTO performance_metrics (time, organization_id, run_id, metric_name, "
            "metric_kind, entity_type, entity_id, sketch, tags) "
            "SELECT at, :org, :run, 'transaction.duration', 'histogram', 'transaction', "
            "  'T' || n, :sketch, jsonb_build_object('count', 199, 'errorCount', 0, "
            "  'controller', false, 'users', jsonb_build_object('0', 10)) "
            "FROM generate_series(CAST(:first AS timestamptz), :last, interval '5 seconds') at, "
            "  generate_series(1, :n) n",
            first=first,
            last=last,
            n=transactions,
            sketch=to_bytes(self.sketch),
        )

    async def shown(self, transaction: str | None = None) -> RunTimeline:
        async with session_for_org(self.org, EVERYTHING) as session:
            return await timeline.for_run(session, self.run, transaction)

    async def extend(self, now: datetime) -> datetime | None:
        async with session_for_org(self.org, EVERYTHING) as session:
            run = await runs.get(session, self.run)
            return await timeline.extend(session, run, org_id=self.org, now=now)


@pytest.fixture
def made(request: pytest.FixtureRequest) -> Iterator[Made]:
    made, project, test = Made(), uuid.uuid4(), uuid.uuid4()
    made.do(
        "INSERT INTO organizations (id, name, slug) VALUES (:org, :slug, :slug)",
        slug=f"charts-{made.org.hex[:8]}",
    )
    made.do(
        "INSERT INTO projects (id, organization_id, name, project_key) "
        "VALUES (:project, :org, 'Shop', 'SHOP')",
        project=project,
    )
    made.do(
        "INSERT INTO performance_tests (id, organization_id, project_id, name, configuration) "
        "VALUES (:test, :org, :project, 'Checkout', '{}')",
        test=test,
        project=project,
    )
    made.do(
        "INSERT INTO test_runs (id, organization_id, project_id, performance_test_id, "
        "run_number, status, trigger_source, configuration_snapshot) VALUES "
        "(:run, :org, :project, :test, 1, 'CHARTED', 'API', "
        " jsonb_build_object('workload', jsonb_build_object('durationSeconds', "
        " CAST(:seconds AS int))))",
        project=project,
        test=test,
        seconds=getattr(request, "param", 600),
    )
    yield made
    made.do("DELETE FROM performance_metrics WHERE run_id = :run")
    made.do("DELETE FROM test_runs WHERE id = :run")
    for table in ("performance_tests", "projects", "organizations"):
        made.do(f"DELETE FROM {table}")  # noqa: S608
    made.engine.dispose()


def _begin(ago: float) -> datetime:
    return datetime.fromtimestamp((time.time() - ago) // 600 * 600, UTC)


async def test_what_was_drawn_stays_and_the_end_is_the_same_picture(made: Made) -> None:
    first = _begin(1800)
    made.windows(first, first + timedelta(seconds=295), 2)
    assert (await made.extend(first + timedelta(seconds=100))) == first + timedelta(seconds=85)
    # Asked again at the same moment, or by another worker: nothing is drawn twice.
    await made.extend(first + timedelta(seconds=100))
    stored = made.do(
        "SELECT jsonb_array_length(points) AS n FROM run_timelines "
        "WHERE run_id = :run AND transaction = 'T1'"
    )
    assert stored.n == 17

    # A page that is opened now has all of it, made before or not.
    during = await made.shown()
    assert (during.step_seconds, during.transactions) == (5, ["T1", "T2"])
    assert [p.requests for p in during.points] == [398] * 60
    while (reached := await made.extend(datetime.now(UTC))) and reached < _begin(0):
        if reached >= first + timedelta(seconds=300):
            break

    async with session_for_org(made.org, EVERYTHING) as session:
        await timeline.finish(session, await runs.get(session, made.run), org_id=made.org)
    # Long after, when its windows are gone.
    made.do("DELETE FROM performance_metrics WHERE run_id = :run")
    after = await made.shown()
    assert after.points == during.points
    assert after.points[7].users == 10
    one = await made.shown("T2")
    assert [p.requests for p in one.points] == [199] * 60


async def test_what_came_late_is_in_the_end(made: Made) -> None:
    first = _begin(1800)
    made.windows(first, first + timedelta(seconds=55), 1)
    await made.extend(first + timedelta(seconds=200))
    made.do("UPDATE performance_metrics SET entity_id = 'T9' WHERE time = :at", at=first)
    async with session_for_org(made.org, EVERYTHING) as session:
        await timeline.finish(session, await runs.get(session, made.run), org_id=made.org)
    assert (await made.shown()).transactions == ["T1", "T9"]


async def test_a_run_of_somebody_else_has_no_charts(made: Made) -> None:
    from plimsoll_api.errors import PlimsollError

    async with session_for_org(uuid.uuid4(), EVERYTHING) as session:
        with pytest.raises(PlimsollError):
            await timeline.for_run(session, made.run, None)
        seen = await session.scalar(sa.text("SELECT count(*) FROM run_timelines"))
    assert seen == 0


@pytest.mark.parametrize("made", [8 * HOUR], indirect=True)
async def test_an_eight_hour_run_opens_in_under_three_seconds(made: Made) -> None:
    """In its last hour, and after it: the promise in the roadmap. Ten transactions make
    fifty-seven thousand windows."""
    first = _begin(8 * HOUR)
    made.windows(first, datetime.now(UTC) - timedelta(seconds=30), 10)
    now = datetime.now(UTC)
    while (reached := await made.extend(now)) and (now - reached).total_seconds() > 140:
        pass

    began = time.monotonic()
    live = await made.shown()
    during = time.monotonic() - began
    async with session_for_org(made.org, EVERYTHING) as session:
        await timeline.finish(session, await runs.get(session, made.run), org_id=made.org)
    began = time.monotonic()
    after = await made.shown("T3")
    afterwards = time.monotonic() - began
    assert max(during, afterwards) < 3, (during, afterwards)
    assert 230 <= len(live.points) <= 250
    assert abs(len(after.points) - len(live.points)) <= 1
    print(f"opened in {during:.2f} s during, {afterwards:.2f} s after")


async def test_the_figures_of_a_run_are_kept_up_and_end_as_they_are_judged(made: Made) -> None:
    first = _begin(1800)
    made.windows(first, first + timedelta(seconds=295), 3)

    async def look(judged: bool = False) -> Any:
        async with session_for_org(made.org, EVERYTHING) as session:
            if judged:
                return (await results.measured(session, made.run)).results
            return await results.for_run(session, made.run)

    assert (await look()).model_dump() == (await look(judged=True)).model_dump()
    kept = await get_bus().kept(results._key(made.run))
    assert kept is not None and len(json.loads(kept)["names"]) == 3

    # Only what is new is read. The rest could be gone, and the figures would stand.
    made.do("DELETE FROM performance_metrics WHERE run_id = :run")
    assert (await look()).total_samples == 60 * 3 * 199
    # More of it, too new to be settled: there at once.
    now = datetime.fromtimestamp(time.time() // 5 * 5, UTC)
    made.windows(now, now, 1)
    found = await look()
    assert found.total_samples == (60 * 3 + 1) * 199
    assert [item.count for item in found.transactions] == [61 * 199, 60 * 199, 60 * 199]


@pytest.mark.parametrize("made", [HOUR], indirect=True)
async def test_an_hour_is_judged_without_being_held(made: Made) -> None:
    first = _begin(2 * HOUR)
    made.windows(first, first + timedelta(seconds=HOUR - 5), 50)
    began = time.monotonic()
    async with session_for_org(made.org, EVERYTHING) as session:
        side = await results.measured(session, made.run)
    assert side.results.total_samples == 36_000 * 199
    assert len(side.stretches[""]) == 12
    # It takes five seconds where this was written, and took twenty before.
    assert time.monotonic() - began < 40
