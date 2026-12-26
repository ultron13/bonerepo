"""Is this run worse than that one, or only different?

No two runs measure the same numbers, so "higher than last time" is true half the
time and means nothing. A change is called one only when both of these hold:

- **It is big enough to matter**: more than the tolerance, and for a response time
  also more than a few milliseconds. This is what covers the difference between two
  runs of the same thing on different days, which no arithmetic on them can see.
- **It is there throughout.** Each run is cut into stretches of time. The stretches
  of the worse one have to rank above the other's further than chance puts them
  (Mann-Whitney), after the other's are moved by part of the tolerance. One bad
  minute is a bad minute and not a regression.

The stretches are worked out once, when a run ends, and kept with its result. So two
runs can be compared long after their windows are gone, in no time.

The figures shown are each run's own, from its own merged histogram. The stretches
are only ranked. Nothing here averages a percentile (ADR-0004).

The run as a whole is worse when all its requests together are, or when one
transaction is by twice the tolerance, or when a transaction is gone.

Three things are judged: the 95th percentile, errors, and throughput. The median and
the 99th are shown beside them. A rule on five numbers at once finds something wrong
with every fifth good release.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from plimsoll_contracts.comparison import Change, ComparedMetric, ComparedTransaction
from plimsoll_contracts.metrics import from_bytes, new_sketch, percentile
from plimsoll_contracts.results import RunMetricsResponse, TransactionSummary

# A 95th percentile of fewer than this is a handful of requests.
FEWEST_REQUESTS = 100
STRETCHES = 12
FEWEST_STRETCHES = 5
CHANCE = 0.01
# Less than this is the clock, whatever percentage it makes.
SMALLEST_MS = 5.0
# In points, not relative: from 0.01% to 0.02% is twice as many of nearly none.
SMALLEST_ERROR_POINTS = 0.005
# How much of the tolerance the stretches have to clear as well.
SHIFT = 1.0
# How much more it takes for one transaction to make the whole run worse. With
# twenty of them, the one that had the unluckiest day is always found.
ALONE = 2

# The key for all requests together. No transaction in JMeter has an empty name.
OVERALL = ""


class Stretch(NamedTuple):
    p95: float
    error_rate: float
    throughput: float


@dataclass(frozen=True)
class Side:
    """One run: what it says of itself, and how it went along the way."""

    results: RunMetricsResponse
    stretches: Mapping[str, Sequence[Stretch]]
    # The same, of the part in which all users were there. Empty when there is none.
    steady: Mapping[str, Sequence[Stretch]] = field(default_factory=dict)


@dataclass(frozen=True)
class Compared:
    verdict: Change
    overall: ComparedTransaction | None
    transactions: list[ComparedTransaction]
    missing: list[str]
    added: list[str]
    # What made the verdict: a transaction that is only a little worse is shown and
    # is not here.
    reasons: list[tuple[str, ComparedMetric]]
    steady: bool


def _cut(rows: Sequence[Any]) -> list[Stretch]:
    by_time: dict[Any, list[Any]] = {}
    for row in rows:
        by_time.setdefault(row.time, []).append(row)
    times = sorted(by_time)
    pieces = min(STRETCHES, len(times))
    found = []
    for piece in range(pieces):
        span = times[len(times) * piece // pieces : len(times) * (piece + 1) // pieces]
        sketch, count, errors = new_sketch(), 0, 0
        for row in (row for at in span for row in by_time[at]):
            sketch.add(from_bytes(row.sketch))
            count += int((row.tags or {}).get("count", 0))
            errors += int((row.tags or {}).get("errorCount", 0))
        if count:
            found.append(Stretch(percentile(sketch, 95), errors / count, count / len(span)))
    return found


def stretches(rows: Sequence[Any]) -> dict[str, list[Stretch]]:
    """A run's windows, as what is kept of them for comparing."""
    by_name: dict[str, list[Any]] = {}
    for row in rows:
        by_name.setdefault(row.entity_id, []).append(row)
    # As `results.summarise` counts them: a controller covers requests that have
    # rows of their own.
    single = [row for row in rows if not (row.tags or {}).get("controller")]
    return {
        OVERALL: _cut(single or rows),
        **{name: _cut(found) for name, found in by_name.items()},
    }


def _by_chance(higher: Sequence[float], lower: Sequence[float]) -> float:
    """How often chance alone would rank `higher` this far above `lower`.

    One-sided Mann-Whitney, by the normal approximation with ties counted: close
    enough from five a side, and there are never more than twelve.
    """
    n, m = len(higher), len(lower)
    above = sum((a > b) + 0.5 * (a == b) for a in higher for b in lower)
    pooled = [*higher, *lower]
    ties = sum(count**3 - count for count in (pooled.count(value) for value in set(pooled)))
    total = n + m
    variance = n * m / 12 * (total + 1 - ties / (total * (total - 1)))
    if variance <= 0:
        # Every value the same: no order to speak of.
        return 1.0
    return 0.5 * math.erfc((above - n * m / 2 - 0.5) / math.sqrt(2 * variance))


def _throughout(higher: Sequence[float], lower: Sequence[float]) -> bool:
    """A very short run has too few stretches to rank, and one from before they were
    kept has none. Then the tolerance decides alone."""
    if min(len(higher), len(lower)) < FEWEST_STRETCHES:
        return True
    return _by_chance(higher, lower) < CHANCE


def _verdict(
    before: float,
    after: float,
    enough: float,
    along: tuple[list[float], list[float]],
    *,
    more_is_worse: bool,
) -> Change:
    if abs(after - before) <= enough:
        return Change.SAME
    old, new = along
    rose = after > before
    moved = [value + (enough if rose else -enough) * SHIFT for value in old]
    if not (_throughout(new, moved) if rose else _throughout(moved, new)):
        return Change.SAME
    return Change.WORSE if rose is more_is_worse else Change.BETTER


def _transaction(
    before: TransactionSummary,
    after: TransactionSummary,
    old: Sequence[Stretch],
    new: Sequence[Stretch],
    tolerance: float,
    *,
    same_load: bool,
    strictness: int = 1,
) -> ComparedTransaction:
    tolerance *= strictness
    few = min(before.count, after.count) < FEWEST_REQUESTS

    def series(read: Callable[[Stretch], float]) -> tuple[list[float], list[float]]:
        return [read(item) for item in old], [read(item) for item in new]

    def compared(metric: str, a: float, b: float, verdict: Change) -> ComparedMetric:
        change = (b - a) / a if a else None
        return ComparedMetric(metric=metric, baseline=a, current=b, change=change, verdict=verdict)

    def judged(metric: str, a: float, b: float, enough: float, **how: Any) -> ComparedMetric:
        verdict = Change.TOO_FEW if few else _verdict(a, b, enough, **how)
        return compared(metric, a, b, verdict)

    return ComparedTransaction(
        transaction=after.transaction,
        controller=after.controller,
        metrics=[
            compared("p50", before.p50, after.p50, Change.NOT_JUDGED),
            judged(
                "p95",
                before.p95,
                after.p95,
                max(before.p95 * tolerance, SMALLEST_MS),
                along=series(lambda item: item.p95),
                more_is_worse=True,
            ),
            compared("p99", before.p99, after.p99, Change.NOT_JUDGED),
            judged(
                "error_rate",
                before.error_rate,
                after.error_rate,
                SMALLEST_ERROR_POINTS * strictness,
                along=series(lambda item: item.error_rate),
                more_is_worse=True,
            ),
            judged(
                "throughput",
                before.throughput,
                after.throughput,
                before.throughput * tolerance,
                along=series(lambda item: item.throughput),
                more_is_worse=False,
            )
            if same_load
            # More users ask for more, and that is not the service's doing.
            else compared("throughput", before.throughput, after.throughput, Change.NOT_JUDGED),
        ],
    )


def _like_with_like(before: Side, after: Side) -> tuple[Side, Side, bool]:
    """The steady part of both, or the whole of both: a run from before the two were
    told apart has its climb in it, and so must the one that is held against it. The
    same for one whose steady part is a handful of requests, and for each transaction."""

    def enough(side: Side) -> set[str]:
        part = side.results.steady
        if part is None or part.overall.count < FEWEST_REQUESTS:
            return set()
        return {OVERALL} | {
            item.transaction for item in part.transactions if item.count >= FEWEST_REQUESTS
        }

    names = enough(before) & enough(after)
    if not names:
        return before, after, False

    def only(side: Side) -> Side:
        judged = side.results.judged()
        transactions = [
            new if new.transaction in names else old
            for old, new in zip(side.results.transactions, judged.transactions, strict=True)
        ]
        return Side(
            results=judged.model_copy(update={"transactions": transactions}),
            stretches={
                name: side.steady.get(name, []) if name in names else found
                for name, found in side.stretches.items()
            },
        )

    return only(before), only(after), True


def compare(before: Side, after: Side, *, tolerance_percent: int, same_load: bool) -> Compared:
    before, after, steady = _like_with_like(before, after)
    tolerance = tolerance_percent / 100
    old = {item.transaction: item for item in before.results.transactions}
    new = {item.transaction: item for item in after.results.transactions}

    def one(name: str, strictness: int) -> ComparedTransaction:
        return _transaction(
            old[name],
            new[name],
            before.stretches.get(name, []),
            after.stretches.get(name, []),
            tolerance,
            same_load=same_load,
            strictness=strictness,
        )

    both = sorted(old.keys() & new.keys())
    transactions = [one(name, 1) for name in both]
    overall = None
    if before.results.overall and after.results.overall:
        overall = _transaction(
            before.results.overall,
            after.results.overall,
            before.stretches.get(OVERALL, []),
            after.stretches.get(OVERALL, []),
            tolerance,
            same_load=same_load,
        )

    whole = [overall] if overall else []
    reasons = [
        (item.transaction, metric)
        for item in [*whole, *(one(name, ALONE) for name in both)]
        for metric in item.metrics
        if metric.verdict is Change.WORSE
    ]
    missing = sorted(name for name in old.keys() - new.keys() if old[name].count >= FEWEST_REQUESTS)
    if reasons or missing:
        verdict = Change.WORSE
    else:
        seen = {metric.verdict for item in whole for metric in item.metrics}
        verdict = next(
            (said for said in (Change.BETTER, Change.SAME) if said in seen), Change.TOO_FEW
        )
    return Compared(
        verdict=verdict,
        overall=overall,
        transactions=transactions,
        missing=missing,
        added=sorted(new.keys() - old.keys()),
        reasons=reasons,
        steady=steady,
    )
