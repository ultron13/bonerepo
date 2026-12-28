"""Merging a run in passing gives what merging it whole would, and holds none of it."""

import json
import random
import tracemalloc
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.services import results
from plimsoll_api.services.folding import Fold, Running
from plimsoll_contracts.metrics import new_sketch, percentile, to_bytes

T0 = datetime(2026, 12, 1, tzinfo=UTC)
RUN = uuid.uuid4()


def _window(at: int, name: str, times: list[int], errors: int, *, group: bool) -> Any:
    sketch = new_sketch()
    for took in times:
        sketch.record_value(took)
    start = T0 + timedelta(seconds=5 * at)
    tags = {
        "count": len(times), "errorCount": errors, "controller": group,
        "min": min(times), "max": max(times), "total": sum(times),
        "began": start.timestamp() + 1, "ended": start.timestamp() + 4,
    }  # fmt: skip
    return SimpleNamespace(
        time=start, entity_id=name, sketch=to_bytes(sketch), tags=tags, times=times
    )


def _run(seed: int, windows: int, *, only_groups: bool = False) -> list[Any]:
    chance = random.Random(seed)  # noqa: S311
    rows = []
    for name, group, busy in (("Buy", True, 1.0), ("Pay", False, 0.8), ("Rare", False, 0.2)):
        for at in range(windows):
            if chance.random() < busy:
                times = [int(chance.lognormvariate(5, 1)) + 1 for _ in range(chance.randint(1, 30))]
                errors = chance.randint(0, len(times))
                rows.append(_window(at, name, times, errors, group=group or only_groups))
    return rows


def _truth(rows: list[Any]) -> tuple[int, int, int, int, int]:
    """From every single time, recorded once."""
    sketch = new_sketch()
    times = [took for row in rows for took in row.times]
    for took in times:
        sketch.record_value(took)
    errors = sum(row.tags["errorCount"] for row in rows)
    return len(times), errors, min(times), percentile(sketch, 50), percentile(sketch, 95)


def _said(item: Any) -> tuple[int, int, int, int, int]:
    return item.count, item.error_count, item.min, item.p50, item.p95


@pytest.mark.parametrize("windows", [3, 12, 13, 100])
@pytest.mark.parametrize("only_groups", [False, True])
def test_every_figure_is_that_of_all_its_requests(windows: int, only_groups: bool) -> None:
    rows = _run(windows, windows, only_groups=only_groups)
    steady_at = (T0 + timedelta(seconds=5 * (windows // 3))).timestamp()
    side = results.side(RUN, rows, steady_at)
    late = [row for row in rows if row.time.timestamp() >= steady_at]
    assert side.results.steady is not None
    for part, there in ((side.results, rows), (side.results.steady, late)):
        for item in part.transactions:
            assert _said(item) == _truth([r for r in there if r.entity_id == item.transaction])
        counted = [row for row in there if only_groups or row.entity_id != "Buy"]
        assert part.overall is not None
        assert _said(part.overall) == _truth(counted)

    # Its stretches: as many windows in each, of what is counted and not of everything.
    counted = [row for row in rows if only_groups or row.entity_id != "Buy"]
    times = sorted({row.time for row in counted})
    pieces = min(12, len(times))
    for piece, stretch in enumerate(side.stretches[""]):
        span = times[len(times) * piece // pieces : len(times) * (piece + 1) // pieces]
        count, errors, _, _, p95 = _truth([row for row in counted if row.time in span])
        assert stretch == (p95, errors / count, count / len(span))


@pytest.mark.parametrize("steady", [None, 0, 20, 500])
def test_a_run_that_goes_on_is_added_to_and_not_merged_again(steady: int | None) -> None:
    rows = _run(7, 60)
    steady_at = None if steady is None else (T0 + timedelta(seconds=5 * steady)).timestamp()
    kept = None
    for looked in (10, 11, 30, 60):
        there = [row for row in rows if row.time < T0 + timedelta(seconds=5 * looked)]
        running = Running(steady_at, json.loads(json.dumps(kept)))
        # The two newest are shown and may still change.
        until = (T0 + timedelta(seconds=5 * (looked - 2))).timestamp()
        new = [r for r in there if r.time.timestamp() >= (running.through or 0)]
        assert kept is None or len(new) < len(there)
        running.add(new, until)
        running.close(until)
        kept = running.kept()
        said = results._response(
            RUN, running.part(steady=False), running.part(steady=True), steady_at, running.began
        )
        assert said == results.side(RUN, there, steady_at).results


def test_what_was_kept_for_another_climb_is_not_used() -> None:
    running = Running(T0.timestamp(), None)
    running.add(_run(1, 5), T0.timestamp() + 99)
    kept = running.close(T0.timestamp() + 99).kept()
    assert Running(T0.timestamp(), kept).through is not None
    assert Running(T0.timestamp() + 5, kept).through is None


def test_a_longer_run_takes_no_more_memory() -> None:
    window = _window(0, "Pay", [100, 200], 0, group=False)

    def peak(windows: int) -> int:
        times = [T0 + timedelta(seconds=5 * at) for at in range(windows)]
        fold = Fold(steady_at=None, times=times, groups=(), only_groups=False)
        tracemalloc.start()
        for name in range(40):
            fold.add(
                SimpleNamespace(
                    time=at, entity_id=f"T{name}", sketch=window.sketch, tags=dict(window.tags)
                )
                for at in times
            )
        fold.close()
        _, most = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return most

    # Eight times as long. When it held its windows, it grew with them.
    assert peak(400) < 1.5 * peak(50)
