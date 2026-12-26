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
import math
import uuid
from datetime import UTC, datetime
from typing import Any

from hdrh.histogram import HdrHistogram
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import metrics as repo
from plimsoll_api.repositories import runs as runs_repo
from plimsoll_api.services.comparison import Side, stretches
from plimsoll_api.services.runs import require
from plimsoll_contracts.metrics import WINDOW_SECONDS, from_bytes, new_sketch, percentile
from plimsoll_contracts.results import RunMetricsResponse, SteadyPart, TransactionSummary
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES


class _Merged:
    def __init__(self) -> None:
        self.sketch: HdrHistogram = new_sketch()
        self.count = self.errors = self.total = self.maximum = 0
        self.minimum: int | None = None
        self.windows: set[Any] = set()
        self.began: list[float] = []
        self.ended: list[float] = []

    def add(self, row: Any) -> None:
        tags = row.tags or {}
        self.sketch.add(from_bytes(row.sketch))
        self.count += int(tags.get("count", 0))
        self.errors += int(tags.get("errorCount", 0))
        self.total += int(tags.get("total", 0))
        self.maximum = max(self.maximum, int(tags.get("max", 0)))
        low = int(tags.get("min", 0))
        self.minimum = low if self.minimum is None else min(self.minimum, low)
        self.windows.add(row.time)
        # A window from a generator older than these is known to its five seconds.
        start = row.time.timestamp()
        self.began.append(tags.get("began") or start)
        self.ended.append(tags.get("ended") or start + WINDOW_SECONDS)

    def span(self) -> float:
        """From the first request to the end of the last, quiet times between
        included: counting only the busy ones would credit a target with the
        throughput of the moments it was answering."""
        if not self.windows:
            return 1.0
        return max(max(self.ended) - min(self.began), 1.0)

    def summary(self, name: str, span: float, *, controller: bool = False) -> TransactionSummary:
        return TransactionSummary(
            transaction=name,
            count=self.count,
            error_count=self.errors,
            error_rate=round(self.errors / self.count, 6) if self.count else 0.0,
            min=self.minimum or 0,
            max=self.maximum,
            mean=round(self.total / self.count, 2) if self.count else 0.0,
            p50=percentile(self.sketch, 50),
            p90=percentile(self.sketch, 90),
            p95=percentile(self.sketch, 95),
            p99=percentile(self.sketch, 99),
            throughput=round(self.count / span, 3),
            controller=controller,
        )


KEPT_RESULTS = "results"
KEPT_STRETCHES = "stretches"
KEPT_STEADY_STRETCHES = "steadyStretches"
KEPT_COMPARISON = "comparison"
# Too much for a list of runs, and of no use in one.
KEPT = (KEPT_RESULTS, KEPT_STRETCHES, KEPT_STEADY_STRETCHES, KEPT_COMPARISON)
OVERALL = "All requests"
# A transaction with less than this of its requests in the steady part belongs to the climb.
STEADY_SHARE = 0.1


def _began(row: Any) -> float:
    return float((row.tags or {}).get("began") or row.time.timestamp())


def steady_from(ramp_up: float, first_requests: list[float], rows: list[Any]) -> float | None:
    """When the last user had been started, at the next window's beginning: a window that
    holds both is neither.

    Each generator adds its users from its own beginning, so the last to begin decides.
    One older than this does not say when that was, and then the first request of all
    stands for them.
    """
    if ramp_up <= 0 or not rows:
        return None
    began = max(first_requests) if first_requests else min(map(_began, rows))
    return math.ceil((began + ramp_up) / WINDOW_SECONDS) * WINDOW_SECONDS


def summarise(
    run_id: uuid.UUID, rows: list[Any], steady_at: float | None = None
) -> RunMetricsResponse:
    whole = _summarise(run_id, rows)
    if steady_at is None:
        return whole
    part = _summarise(run_id, [row for row in rows if row.time.timestamp() >= steady_at])
    if part.overall is None:
        # It ended before they were all there.
        return whole
    counted = {item.transaction: item.count for item in whole.transactions}
    whole.steady = SteadyPart(
        began_at=datetime.fromtimestamp(steady_at, UTC),
        left_out_seconds=round(steady_at - min(map(_began, rows)), 1),
        transactions=[
            item
            for item in part.transactions
            if item.count >= STEADY_SHARE * counted[item.transaction]
        ],
        overall=part.overall,
    )
    return whole


def _summarise(run_id: uuid.UUID, rows: list[Any]) -> RunMetricsResponse:
    grouped: dict[str, _Merged] = {}
    controllers: set[str] = set()
    for row in rows:
        grouped.setdefault(row.entity_id, _Merged()).add(row)
        if (row.tags or {}).get("controller"):
            controllers.add(row.entity_id)

    # A controller's row covers requests that have rows of their own, so
    # counting both counts them twice. When a plan reports only its
    # controllers, they are all there is.
    requests = grouped.keys() - controllers or controllers
    overall = _Merged()
    for row in rows:
        if row.entity_id in requests:
            overall.add(row)

    # One span for all of them. Over its own, a request made once in an hour would
    # look like one every few seconds.
    span = overall.span()
    return RunMetricsResponse(
        run_id=run_id,
        total_samples=overall.count,
        total_errors=overall.errors,
        transactions=[
            merged.summary(name, span, controller=name in controllers)
            for name, merged in sorted(grouped.items())
        ],
        overall=overall.summary(OVERALL, span) if rows else None,
    )


def side(run_id: uuid.UUID, rows: list[Any], steady_at: float | None = None) -> Side:
    results = summarise(run_id, rows, steady_at)
    steady = [row for row in rows if results.steady and row.time >= results.steady.began_at]
    return Side(results=results, stretches=stretches(rows), steady=stretches(steady))


async def _windows(session: AsyncSession, run: Any) -> tuple[list[Any], float | None]:
    rows = await repo.windows_for_run(session, run.id)
    workload = run.configuration_snapshot.get("workload") or {}
    said = [
        (item.health or {}).get("first_request")
        for item in await runs_repo.generators_for(session, run.id)
    ]
    firsts = [first for first in said if first is not None]
    return rows, steady_from(workload.get("rampUpSeconds", 0), firsts, rows)


async def for_run(session: AsyncSession, run_id: uuid.UUID) -> RunMetricsResponse:
    # require() first: authorisation belongs to the run row, and a run that
    # does not exist has no results to describe.
    run = await require(session, run_id)
    kept = (run.summary or {}).get(KEPT_RESULTS)
    if kept and run.status in TERMINAL_RUN_STATUSES:
        # What it was judged on, and minutes of arithmetic already done.
        return RunMetricsResponse.model_validate(kept)
    rows, steady_at = await _windows(session, run)
    # Merging sketches is arithmetic over every window of the run: enough of it
    # that other requests would notice if it held the event loop.
    return await asyncio.to_thread(summarise, run_id, rows, steady_at)


async def measured(session: AsyncSession, run_id: uuid.UUID) -> Side:
    """The run from its windows, with what comparing it later will need of them."""
    rows, steady_at = await _windows(session, await require(session, run_id))
    return await asyncio.to_thread(side, run_id, rows, steady_at)
