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
import uuid
from typing import Any

from hdrh.histogram import HdrHistogram
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import metrics as repo
from plimsoll_api.services.runs import require
from plimsoll_contracts.metrics import WINDOW_SECONDS, from_bytes, new_sketch, percentile
from plimsoll_contracts.results import RunMetricsResponse, TransactionSummary


class _Merged:
    def __init__(self) -> None:
        self.sketch: HdrHistogram = new_sketch()
        self.count = self.errors = self.total = self.maximum = 0
        self.minimum: int | None = None
        self.windows: set[Any] = set()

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

    def summary(self, name: str, *, controller: bool = False) -> TransactionSummary:
        # The span from the first window with a sample to the last, quiet ones
        # between included. Counting only busy windows would credit a target
        # with the throughput of the moments it was answering.
        span = WINDOW_SECONDS
        if self.windows:
            span += int((max(self.windows) - min(self.windows)).total_seconds())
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
OVERALL = "All requests"


def summarise(run_id: uuid.UUID, rows: list[Any]) -> RunMetricsResponse:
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

    return RunMetricsResponse(
        run_id=run_id,
        total_samples=overall.count,
        total_errors=overall.errors,
        transactions=[
            merged.summary(name, controller=name in controllers)
            for name, merged in sorted(grouped.items())
        ],
        overall=overall.summary(OVERALL) if rows else None,
    )


async def for_run(session: AsyncSession, run_id: uuid.UUID) -> RunMetricsResponse:
    # require() first: authorisation belongs to the run row, and a run that
    # does not exist has no results to describe.
    run = await require(session, run_id)
    rows = await repo.windows_for_run(session, run_id)
    kept = (run.summary or {}).get(KEPT_RESULTS)
    if not rows and kept:
        return RunMetricsResponse.model_validate(kept)
    # Merging sketches is arithmetic over every window of the run: enough of it
    # that other requests would notice if it held the event loop.
    return await asyncio.to_thread(summarise, run_id, rows)
