"""How a run went, moment by moment: what its charts are drawn from.

A point is a stretch of time, as wide as the length of the test asks for, and always the
same for one test: a chart that is drawn while a run goes on is the chart that is there
afterwards. Its percentiles are read once, from the windows in it merged together
(ADR-0004), and never made from those of smaller stretches.

The worker makes them as the run goes on, so that whoever opens an eight-hour run in its
seventh hour does not wait for seven hours to be merged. What it has not made yet is made
when it is asked for: a few windows.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from hdrh.histogram import HdrHistogram
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import destinations as shape
from plimsoll_api.repositories import metrics
from plimsoll_api.repositories import timelines as repo
from plimsoll_api.services.runs import require
from plimsoll_contracts.metrics import WINDOW_SECONDS, from_bytes, new_sketch, percentile
from plimsoll_contracts.results import RunTimeline, TimelinePoint
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES

# As many as a screen can show, and few enough to read as a table.
MOST_POINTS = 240
STEPS = (5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600)
# A plan with a name for every address has thousands. The busiest are drawn.
MOST_TRANSACTIONS = 50
# A window is sent a little after it has ended, by each generator in its own time. Drawn
# too early, a chart ends in a drop that was never there.
SETTLED_SECONDS = 15
# So that catching up after a pause is many short pieces of work.
MOST_AT_ONCE = 20
# A generator from which no request came back says nothing about its users for as long.
USERS_REMEMBERED_SECONDS = 60
OVERALL = ""


class Point(NamedTuple):
    """As it is kept: a list, in this order."""

    at: float
    # Less than a step at both ends of a run.
    seconds: float
    requests: int
    errors: int
    p50: int
    p95: int
    p99: int
    # By generator, for all requests together only.
    users: dict[str, int] | None = None


def step_for(duration_seconds: int) -> int:
    return next((step for step in STEPS if duration_seconds / step <= MOST_POINTS), STEPS[-1])


def _bucket(at: datetime, step: int) -> int:
    return int(at.timestamp() // step) * step


class _Merged:
    def __init__(self) -> None:
        self.sketch: HdrHistogram = new_sketch()
        self.requests = self.errors = 0

    def add(self, sketch: HdrHistogram, requests: int, errors: int) -> None:
        self.sketch.add(sketch)
        self.requests += requests
        self.errors += errors

    def point(self, at: int, seconds: float, users: dict[str, int] | None = None) -> Point:
        p50, p95, p99 = (percentile(self.sketch, share) for share in (50, 95, 99))
        return Point(at, seconds, self.requests, self.errors, p50, p95, p99, users)


class _Drawing:
    """Points from windows in order of time, one stretch open at once.

    `began` is when the run's first request did, if that is among these rows, and `latest`
    when the last of them can have ended: they make the first and the last stretch shorter
    than the others. `groups_count` is for a plan that reports nothing but its groups.
    """

    def __init__(
        self,
        step: int,
        *,
        names: Iterable[str],
        groups_count: bool,
        began: float | None,
        latest: float,
    ) -> None:
        self._step = step
        self._names = set(names)
        self._groups_count = groups_count
        self._began = began
        self._latest = latest
        self._at: int | None = None
        self.series: dict[str, list[Point]] = {OVERALL: []}

    def _open(self, at: int) -> None:
        self._at = at
        self._whole, self._each = _Merged(), dict[str, _Merged]()
        self._users: dict[str, int] = {}

    def add(self, rows: Iterable[Any]) -> None:
        for row in rows:
            if (at := _bucket(row.time, self._step)) != self._at:
                self.close()
                self._open(at)
            tags = row.tags or {}
            said = (from_bytes(row.sketch), int(tags.get("count", 0)), int(tags["errorCount"]))
            if self._groups_count or not tags.get("controller"):
                self._whole.add(*said)
            if row.entity_id in self._names:
                self._each.setdefault(row.entity_id, _Merged()).add(*said)
            for generator, count in (tags.get("users") or {}).items():
                self._users[generator] = max(self._users.get(generator, 0), int(count))

    def close(self) -> dict[str, list[Point]]:
        if (at := self._at) is not None:
            start = at if self._began is None else max(at, self._began)
            seconds = round(max(min(at + self._step, self._latest) - start, 1.0), 3)
            # Groups alone are not requests. They are drawn under their own names.
            if self._whole.requests:
                self.series[OVERALL].append(self._whole.point(at, seconds, self._users or None))
            for name, merged in self._each.items():
                self.series.setdefault(name, []).append(merged.point(at, seconds))
            self._at = None
        return self.series


def build(
    rows: Sequence[Any],
    step: int,
    *,
    groups_count: bool,
    opening: bool,
    closing: bool,
    names: Iterable[str] | None = None,
) -> dict[str, list[Point]]:
    """Points by transaction, all requests under no name.

    `opening` and `closing` say whether the run's first and last request are among these
    rows.
    """
    if not rows:
        return {}
    if names is None:
        asked = Counter[str]()
        for row in rows:
            asked[row.entity_id] += int((row.tags or {}).get("count", 0))
        names = [name for name, _ in asked.most_common(MOST_TRANSACTIONS)]
    began = min(float((row.tags or {}).get("began") or row.time.timestamp()) for row in rows)
    latest = max(row.time.timestamp() for row in rows) + WINDOW_SECONDS
    if closing:
        latest = min(latest, max(float((r.tags or {}).get("ended") or latest) for r in rows))
    drawing = _Drawing(
        step,
        names=names,
        groups_count=groups_count,
        began=began if opening else None,
        latest=latest,
    )
    drawing.add(sorted(rows, key=lambda row: row.time))
    return drawing.close()


async def extend(
    session: AsyncSession, run: Any, *, org_id: uuid.UUID, now: datetime
) -> datetime | None:
    """Make the points whose time is past. Returns how far they go now."""
    step = step_for(int(run.configuration_snapshot["workload"]["durationSeconds"]))
    done = await repo.through(session, run.id)
    since = done or await repo.first_window(session, run.id)
    if since is None:
        return None
    since = datetime.fromtimestamp(_bucket(since, step), UTC)
    settled = _bucket(now - timedelta(seconds=SETTLED_SECONDS), step)
    until = datetime.fromtimestamp(min(settled, since.timestamp() + MOST_AT_ONCE * step), UTC)
    if until <= since:
        return done
    rows = await repo.windows(session, run.id, since=since, before=until)
    groups_count = await shape.reports_only_controllers(session, run.id)
    before = await repo.names(session, run.id) - {OVERALL}
    # Those that are drawn stay, and new ones fill what room there is.
    room = MOST_TRANSACTIONS - len(before)
    fresh = Counter(row.entity_id for row in rows if row.entity_id not in before)
    names = [*before, *(name for name, _ in fresh.most_common(room))]
    series = await asyncio.to_thread(
        build,
        rows,
        step,
        groups_count=groups_count,
        opening=done is None,
        closing=False,
        names=names,
    )
    # Even without a request: a target that does not answer is not looked at for ever.
    series.setdefault(OVERALL, [])
    for name, points in series.items():
        await repo.append(
            session,
            org_id=org_id,
            run_id=run.id,
            transaction=name,
            points=points,
            through=until,
        )
    return until


async def finish(session: AsyncSession, run: Any, *, org_id: uuid.UUID) -> None:
    """All of it again, with what came late, when no more can come. Read as a stream: a run
    of any length is a stretch at a time in memory."""
    latest = await metrics.ended(session, run.id)
    if latest is None:
        return
    names = await metrics.names(session, run.id)
    drawing = _Drawing(
        step_for(int(run.configuration_snapshot["workload"]["durationSeconds"])),
        names=list(names)[:MOST_TRANSACTIONS],
        groups_count=all(names.values()),
        began=await metrics.began(session, run.id),
        latest=latest,
    )
    last = datetime.fromtimestamp(latest, UTC)
    async for rows in metrics.windows_by_time(session, run.id):
        await asyncio.to_thread(drawing.add, rows)
        last = rows[-1].time
    series = await asyncio.to_thread(drawing.close)
    await repo.replace(session, org_id=org_id, run_id=run.id, series=series, through=last)


def _present(whole: list[Point], wanted: list[Point], step: int) -> list[TimelinePoint]:
    """With the times in which nothing came back, which are the ones to look at."""
    if not whole:
        return []
    by_time = {int(point.at): point for point in whole}
    chosen = {int(point.at): point for point in wanted}
    seen: dict[str, tuple[int, int]] = {}
    shown = []
    for at in range(min(by_time), max(by_time) + step, step):
        overall, point = by_time.get(at), chosen.get(at)
        for generator, count in ((overall and overall.users) or {}).items():
            seen[generator] = (at, count)
        there = [
            count
            for last, count in seen.values()
            if at - last <= max(USERS_REMEMBERED_SECONDS, step)
        ]
        seconds = overall.seconds if overall else step
        shown.append(
            TimelinePoint(
                at=datetime.fromtimestamp(at, UTC),
                requests=point.requests if point else 0,
                errors=point.errors if point else 0,
                error_rate=round(point.errors / point.requests, 6)
                if point and point.requests
                else None,
                throughput=round(point.requests / seconds, 3) if point else 0.0,
                p50=point.p50 if point else None,
                p95=point.p95 if point else None,
                p99=point.p99 if point else None,
                users=sum(there) if there else None,
            )
        )
    return shown


async def for_run(session: AsyncSession, run_id: uuid.UUID, transaction: str | None) -> RunTimeline:
    # First: another organisation's run has no charts because it is not there.
    run = await require(session, run_id)
    workload = run.configuration_snapshot.get("workload") or {}
    step = step_for(int(workload.get("durationSeconds") or MOST_POINTS * STEPS[0]))
    wanted = transaction or OVERALL
    kept = {row.transaction: row for row in await repo.kept(session, run_id, wanted)}
    names = {name for name in kept if name != OVERALL}

    def points(name: str) -> list[Point]:
        return [Point(*item) for item in kept[name].points] if name in kept else []

    whole, chosen = points(OVERALL), points(wanted)
    head = kept.get(OVERALL)
    if head is None or not head.complete:
        over = run.status in TERMINAL_RUN_STATUSES
        settled = datetime.now(UTC) - timedelta(seconds=SETTLED_SECONDS)
        rows = await repo.windows(
            session,
            run_id,
            since=head.through if head else None,
            before=None if over else settled - timedelta(seconds=WINDOW_SECONDS),
        )
        rest = await asyncio.to_thread(
            build,
            rows,
            step,
            groups_count=await shape.reports_only_controllers(session, run_id),
            opening=head is None,
            closing=over,
            names=[*names, wanted] if head else None,
        )
        names |= rest.keys() - {OVERALL}
        whole += rest.get(OVERALL, [])
        chosen += rest.get(wanted, []) if wanted != OVERALL else rest.get(OVERALL, [])
    return RunTimeline(
        run_id=run_id,
        step_seconds=step,
        transaction=transaction or None,
        transactions=sorted(names),
        points=_present(whole, chosen, step),
    )
