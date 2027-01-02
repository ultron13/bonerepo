"""Deriving percentiles, once, from a merged distribution.

Every window for a transaction is merged into one histogram and every
percentile comes off that one histogram. There is no code path here that reads
a percentile from a row, and there must not be: percentiles are order
statistics, and no arithmetic on summarised ones recovers the truth (ADR-0004,
invariant 2).

A run that finished also keeps these numbers in its summary, because the
windows they came from are deleted after the retention period and the run is
not. That copy is a record of an answer, never an input to another one.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.messaging import RedisStreamBus, get_bus
from plimsoll_api.repositories import metrics as repo
from plimsoll_api.repositories import runs as runs_repo
from plimsoll_api.services import capacity, presence
from plimsoll_api.services.comparison import Side
from plimsoll_api.services.folding import Fold, Folded, Running
from plimsoll_api.services.runs import require
from plimsoll_contracts.metrics import WINDOW_SECONDS
from plimsoll_contracts.results import RunMetricsResponse, SteadyPart
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES

KEPT_RESULTS = "results"
KEPT_STRETCHES = "stretches"
KEPT_STEADY_STRETCHES = "steadyStretches"
KEPT_COMPARISON = "comparison"
# Too much for a list of runs, and of no use in one.
KEPT = (KEPT_RESULTS, KEPT_STRETCHES, KEPT_STEADY_STRETCHES, KEPT_COMPARISON)
OVERALL = "All requests"
# A transaction with less than this of its requests in the steady part belongs to the climb.
STEADY_SHARE = 0.1
# What a limit may rest on, when there was more: a ramp-up nearly as long as its test leaves
# the last few requests, and those would answer for thousands.
FEWEST_JUDGED = 100


# A window is sent a little after it has ended. What is newer is shown and not yet kept.
SETTLED_SECONDS = 15
# The worker keeps the figures of a run that goes on up with it, this often.
KEEP_UP_SECONDS = 60


def steady_from(ramp_up: float, first_requests: list[float], began: float | None) -> float | None:
    """When the last user had been started, at the next window's beginning: a window that
    holds both is neither.

    Each generator adds its users from its own beginning, so the last to begin decides.
    One older than this does not say when that was, and then `began`, the first request
    of all, stands for them.
    """
    if ramp_up <= 0 or began is None:
        return None
    last = max(first_requests) if first_requests else began
    return math.ceil((last + ramp_up) / WINDOW_SECONDS) * WINDOW_SECONDS


def enough(steady: int, whole: int) -> bool:
    """Half of a small run is as much of it as anybody has."""
    return steady >= min(FEWEST_JUDGED, whole / 2)


def _response(
    run_id: uuid.UUID, whole: Folded, steady: Folded, steady_at: float | None, began: float | None
) -> RunMetricsResponse:
    counted = {item.transaction: item.count for item in whole.summaries}
    part = None
    if steady_at is not None and began is not None and not steady.overall.empty:
        # Empty when it ended before they were all there.
        part = SteadyPart(
            began_at=datetime.fromtimestamp(steady_at, UTC),
            left_out_seconds=round(steady_at - began, 1),
            transactions=[
                item
                for item in steady.transactions()
                if item.count >= STEADY_SHARE * counted[item.transaction]
                and enough(item.count, counted[item.transaction])
            ],
            overall=steady.summary(OVERALL),
            judged=enough(steady.overall.count, whole.overall.count),
        )
    return RunMetricsResponse(
        run_id=run_id,
        total_samples=whole.overall.count,
        total_errors=whole.overall.errors,
        transactions=whole.transactions(),
        overall=None if whole.overall.empty else whole.summary(OVERALL),
        steady=part,
    )


def _side(run_id: uuid.UUID, fold: Fold, steady_at: float | None) -> Side:
    results = _response(run_id, fold.whole, fold.steady, steady_at, fold.began)
    return Side(
        results=results,
        stretches=fold.whole.all_stretches(),
        steady=fold.steady.all_stretches() if results.steady else {},
    )


def side(run_id: uuid.UUID, rows: Sequence[Any], steady_at: float | None = None) -> Side:
    """From windows that are at hand, in any order."""
    groups = {row.entity_id for row in rows if (row.tags or {}).get("controller")}
    only_groups = groups == {row.entity_id for row in rows}
    fold = Fold(
        steady_at=steady_at,
        times={row.time for row in rows if only_groups or row.entity_id not in groups},
        groups=groups,
        only_groups=only_groups,
    )
    fold.add(sorted(rows, key=lambda row: (row.entity_id, row.time)))
    return _side(run_id, fold.close(), steady_at)


async def _steady_at(session: AsyncSession, run: Any) -> float | None:
    workload = run.configuration_snapshot.get("workload") or {}
    said = [
        (item.health or {}).get("first_request")
        for item in await runs_repo.generators_for(session, run.id)
    ]
    return steady_from(
        workload.get("rampUpSeconds", 0),
        [first for first in said if first is not None],
        await repo.began(session, run.id),
    )


async def load_expected(
    session: AsyncSession, run: Any, generators: Sequence[Any]
) -> dict[int, tuple[float, float]]:
    """For each generator, from when to when all of its users should have been at work, by
    the clock of the measurements.

    Each from the first request of its own load: what prepares it takes the time it takes.
    Without its last window, in which users leave as they should, and without what the
    engine was not there for, which is told apart.
    """
    workload = run.configuration_snapshot["workload"]
    began = await repo.began(session, run.id)
    if began is None:
        return {}
    expected = {}
    for row in generators:
        health = row.health or {}
        first = health.get("first_request") or began
        since = first + workload.get("rampUpSeconds", 0)
        until = min(first + workload["durationSeconds"], health.get("load_over") or math.inf)
        if since < until - WINDOW_SECONDS:
            expected[row.ordinal] = (since, until - WINDOW_SECONDS)
    return expected


async def presence_of(
    session: AsyncSession, run: Any, generators: Sequence[Any], usual: Mapping[str, float]
) -> dict[int, presence.Presence]:
    """Whether each generator's users were at work for as long as they should have been."""
    expected = await load_expected(session, run, generators)
    there: dict[int, dict[int, int]] = {}
    for row in await repo.users_by_window(session, run.id):
        there.setdefault(row.ordinal, {})[row.at] = row.users
    # Only for these does it matter what was being waited for, and most runs have none.
    empty = {
        at
        for ordinal, when in expected.items()
        for at in presence.windows(when)
        if at not in there.get(ordinal, {})
    }
    waits = (
        []
        if not empty
        else [
            presence.Wait(
                at=row.at,
                ended=row.ended,
                name=row.name,
                users={int(ordinal): int(users) for ordinal, users in (row.users or {}).items()},
            )
            for row in await repo.slow_windows(session, run.id, since=min(empty), before=max(empty))
        ]
    )
    return {
        row.ordinal: presence.look(
            row.ordinal,
            row.assigned_users,
            expected[row.ordinal],
            there.get(row.ordinal, {}),
            waits,
            usual,
            may_miss=capacity.GONE_SHARE,
            may_miss_people=capacity.GONE,
        )
        for row in generators
        if row.ordinal in expected
    }


async def measured(session: AsyncSession, run_id: uuid.UUID) -> Side:
    """The run from its windows, with what comparing it later will need of them."""
    run = await require(session, run_id)
    steady_at = await _steady_at(session, run)
    names = await repo.names(session, run_id)
    groups = [name for name, group in names.items() if group]
    only_groups = len(groups) == len(names)
    times = await repo.times(session, run_id, but=[] if only_groups else groups)
    fold = Fold(steady_at=steady_at, times=times, groups=groups, only_groups=only_groups)
    # Merging sketches is arithmetic over every window of the run: enough of it
    # that whatever else goes on would notice if it held the event loop.
    async for rows in repo.windows_by_name(session, run_id):
        await asyncio.to_thread(fold.add, rows)
    await asyncio.to_thread(fold.close)
    return await asyncio.to_thread(_side, run_id, fold, steady_at)


def _key(run_id: uuid.UUID) -> str:
    return f"plimsoll:run:{run_id}:figures"


async def _so_far(session: AsyncSession, run: Any, bus: RedisStreamBus) -> RunMetricsResponse:
    steady_at = await _steady_at(session, run)
    kept = await bus.kept(_key(run.id))
    running = await asyncio.to_thread(
        lambda: Running(steady_at, json.loads(kept) if kept is not None else None)
    )
    settled = (time.time() - SETTLED_SECONDS) // WINDOW_SECONDS * WINDOW_SECONDS
    # Never back: what is in it cannot be taken out.
    until = max(settled, running.through or 0.0)
    since = None if running.through is None else datetime.fromtimestamp(running.through, UTC)
    moved = running.through is None or until - running.through >= KEEP_UP_SECONDS
    if not moved and running.through is not None:
        until = running.through
    async for rows in repo.windows_by_name(session, run.id, since=since):
        await asyncio.to_thread(running.add, rows, until)
    await asyncio.to_thread(running.close, until)
    if moved and running.began is not None:
        await bus.keep(_key(run.id), await asyncio.to_thread(json.dumps, running.kept()))
    return await asyncio.to_thread(
        lambda: _response(
            run.id,
            running.part(steady=False),
            running.part(steady=True),
            steady_at,
            running.began,
        )
    )


async def for_run(session: AsyncSession, run_id: uuid.UUID) -> RunMetricsResponse:
    # require() first: authorisation belongs to the run row, and a run that
    # does not exist has no results to describe.
    run = await require(session, run_id)
    kept = (run.summary or {}).get(KEPT_RESULTS)
    over = run.status in TERMINAL_RUN_STATUSES
    if kept and over:
        # What it was judged on, and minutes of arithmetic already done.
        return RunMetricsResponse.model_validate(kept)
    if over:
        # Cancelled, or from before they were kept. What came late is in this.
        return (await measured(session, run_id)).results
    return await _so_far(session, run, get_bus())


async def keep_up(session: AsyncSession, run: Any) -> None:
    """So that whoever opens a run in its seventh hour does not wait for seven to be
    merged."""
    await _so_far(session, run, get_bus())
