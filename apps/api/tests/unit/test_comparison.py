"""Worse, or only different? Runs made up here, so that the answer is known."""

import random
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.services.baselines import as_rule, between, same_load, sentence
from plimsoll_api.services.comparison import Side, compare
from plimsoll_api.services.results import side, summarise
from plimsoll_contracts.comparison import Change, RunComparison
from plimsoll_contracts.metrics import new_sketch, to_bytes
from plimsoll_contracts.performance_tests import WorkloadSpec

START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _run(
    seed: int,
    *,
    slower: float = 1.0,
    failing: float = 0.0,
    windows: int = 60,
    each: int = 40,
    names: tuple[str, ...] = ("Browse", "Checkout"),
    only: str | None = None,
    bad_minute: bool = False,
    climb: int = 0,
    climb_slower: float = 1.0,
    told_apart: bool = True,
) -> Side:
    """Five minutes of requests, in windows of five seconds."""
    chance = random.Random(seed)  # noqa: S311
    # No two days are alike, whatever was released between them.
    day = chance.gauss(1, 0.03)
    rows: list[Any] = []
    for window in range(windows):
        for name in names:
            sketch, times, errors = new_sketch(), [], 0
            # Users are added one after another, and the service feels each of them.
            share = min((window + 1) / climb, 1.0) if climb else 1.0
            sent = max(int(each * share), 1)
            for _ in range(sent):
                took = chance.lognormvariate(4.6, 0.4) * day
                if only in (None, name):
                    took *= slower
                if bad_minute and 20 <= window < 24:
                    took *= 6
                took *= (0.4 + 0.6 * share) * (climb_slower if share < 1 else 1)
                times.append(max(int(took), 1))
                sketch.record_value(times[-1])
                errors += chance.random() < failing
            at = START + timedelta(seconds=5 * window)
            tags = {
                "count": sent,
                "errorCount": errors,
                "min": min(times),
                "max": max(times),
                "total": sum(times),
                "controller": False,
            }
            rows.append(
                SimpleNamespace(time=at, entity_id=name, sketch=to_bytes(sketch), tags=tags)
            )
    steady_at = START.timestamp() + 5 * climb if climb and told_apart else None
    return side(uuid.uuid4(), rows, steady_at)


def _verdict(before: Side, after: Side, tolerance: int = 10) -> Change:
    return compare(before, after, tolerance_percent=tolerance, same_load=True).verdict


def test_the_same_thing_twice_is_not_a_regression() -> None:
    """A gate that cries wolf is switched off. One in twenty is the most to accept."""
    alarms = sum(_verdict(_run(seed), _run(seed + 1000)) is Change.WORSE for seed in range(20))
    assert alarms <= 1


def test_a_third_slower_is_found_every_time() -> None:
    found = [_verdict(_run(seed), _run(seed + 1000, slower=1.35)) for seed in range(10)]
    assert found == [Change.WORSE] * 10
    assert _verdict(_run(1, slower=1.35), _run(2)) is Change.BETTER


def test_one_bad_minute_is_not_a_slower_release() -> None:
    assert _verdict(_run(1), _run(2, bad_minute=True)) is Change.SAME


def test_one_transaction_can_be_what_is_wrong() -> None:
    found = compare(
        _run(1), _run(2, slower=1.8, only="Checkout"), tolerance_percent=10, same_load=True
    )
    assert found.verdict is Change.WORSE
    assert "Checkout" in {name for name, _ in found.reasons}
    assert "Browse" not in {name for name, _ in found.reasons}


def test_errors_count_in_points_and_not_in_multiples() -> None:
    # Twice as many of almost none is still almost none.
    assert _verdict(_run(1, failing=0.0005), _run(2, failing=0.001)) is Change.SAME
    assert _verdict(_run(1), _run(2, failing=0.05)) is Change.WORSE


def test_a_transaction_that_is_gone_is_worse() -> None:
    found = compare(_run(1), _run(2, names=("Browse",)), tolerance_percent=10, same_load=True)
    assert found.verdict is Change.WORSE
    assert found.missing == ["Checkout"]


def test_a_handful_of_requests_says_nothing() -> None:
    def few(seed: int, slower: float = 1.0) -> Side:
        return _run(seed, slower=slower, windows=6, each=3)

    assert _verdict(few(1), few(2, slower=3)) is Change.TOO_FEW


def test_more_users_are_not_a_change_in_throughput() -> None:
    found = compare(_run(1, each=20), _run(2, each=40), tolerance_percent=10, same_load=False)
    assert found.overall is not None
    said = {metric.metric: metric.verdict for metric in found.overall.metrics}
    assert said["throughput"] is Change.NOT_JUDGED
    assert found.verdict is Change.SAME


def _row(number: int, **workload: int) -> Any:
    # Written as a run writes it, so that a name read from it is a name that is there.
    load = {"virtual_users": 10, "duration_seconds": 300, "ramp_up_seconds": 0, **workload}
    asked = WorkloadSpec(generator_pool_id=uuid.uuid4(), **load)
    snapshot = {
        "workload": asked.model_dump(mode="json"),
        "plans": [{"planPath": "a.jmx"}],
        "generators": [{}],
        "pool": {"image": "x"},
    }
    return SimpleNamespace(
        id=uuid.uuid4(),
        run_number=number,
        performance_test_id="t",
        degraded=False,
        configuration_snapshot=snapshot,
    )


def test_a_different_load_is_noticed() -> None:
    assert same_load(_row(1), _row(2))
    for changed in ("virtual_users", "duration_seconds", "ramp_up_seconds"):
        assert not same_load(_row(1), _row(2, **{changed: 60}))


def _said(after: Side, **workload: int) -> tuple[RunComparison, Any, Any]:
    old, new = _row(41), _row(42, **workload)
    return between(old, _run(1), new, after, 10)[0], old, new


PINNED = {"runNumber": 41, "tolerancePercent": 10}


def test_a_gate_says_what_got_worse() -> None:
    said, *_ = _said(_run(2, slower=1.5))
    rule = as_rule(said, PINNED, alike=True)
    assert rule["verdict"] == "FAIL"
    assert rule["name"] == "No worse than run 41"
    assert "95th percentile" in rule["detail"]
    assert "was" in rule["detail"]
    assert as_rule(_said(_run(2))[0], PINNED, alike=True)["verdict"] == "PASS"


def test_a_gate_that_cannot_see_does_not_open() -> None:
    said, *_ = _said(_run(2), virtual_users=50)
    assert any("same load" in warning for warning in said.warnings)
    assert as_rule(said, PINNED, alike=False)["verdict"] == "SKIPPED"
    assert as_rule(None, PINNED, alike=True)["verdict"] == "SKIPPED"


def test_a_sentence_for_each_measure() -> None:
    metric = SimpleNamespace(metric="p95", baseline=610.0, current=820.0, change=0.344)
    assert sentence("Checkout", metric) == (  # type: ignore[arg-type]
        "Checkout: 95th percentile 820 ms, was 610 ms (+34%)."
    )


def _timed(count: int, start: float, took: float, name: str = "Browse") -> Any:
    """One window that knows when its requests were."""
    sketch = new_sketch()
    sketch.record_value(100)
    window = datetime.fromtimestamp(start // 5 * 5, UTC)
    tags = {"count": count, "errorCount": 0, "min": 1, "max": 1, "total": 1}
    return SimpleNamespace(
        time=window,
        entity_id=name,
        sketch=to_bytes(sketch),
        tags={**tags, "began": start, "ended": start + took},
    )


@pytest.mark.parametrize("phase", [0.0, 1.3, 4.9])
@pytest.mark.parametrize("seconds", [10, 15, 60])
def test_ten_a_second_reads_as_ten(phase: float, seconds: int) -> None:
    """Rounded out to whole windows, a ten second run at ten a second read 6.7."""
    begin = START.timestamp() + phase
    at, rows = begin, []
    while at < begin + seconds:
        until = min((at // 5 + 1) * 5, begin + seconds)
        rows.append(_timed(round((until - at) * 10), at, until - at))
        at = until
    overall = summarise(uuid.uuid4(), rows).overall
    assert overall is not None
    assert overall.throughput == pytest.approx(10, rel=0.02)


def test_a_rare_request_is_rare() -> None:
    begin = START.timestamp()
    rows = [_timed(50, begin + 5 * index, 5) for index in range(120)]
    rows.append(_timed(1, begin + 300, 0.1, name="Report"))
    found = {item.transaction: item for item in summarise(uuid.uuid4(), rows).transactions}
    assert found["Report"].throughput == pytest.approx(1 / 600, abs=0.001)


def test_two_runs_are_compared_from_when_all_their_users_were_there() -> None:
    """A third of the time is the climb. A slower start is not a
    slower service, and a slower service is not hidden by a quick start."""

    def run(seed: int, **how: Any) -> Side:
        return _run(seed, climb=20, **how)

    alarms = sum(_verdict(run(seed), run(seed + 1000)) is Change.WORSE for seed in range(20))
    assert alarms <= 1
    assert [_verdict(run(s), run(s + 1000, slower=1.35)) for s in range(10)] == [Change.WORSE] * 10
    same = [_verdict(run(s), run(s + 1000, climb_slower=2.0)) for s in range(10)]
    assert same.count(Change.WORSE) <= 1
    assert compare(run(1), run(2), tolerance_percent=10, same_load=True).steady


def test_a_baseline_from_before_is_compared_whole_with_whole() -> None:
    """Its climb is in it. Held against a steady part, every later run would look slower."""
    old = [_run(seed, climb=20, told_apart=False) for seed in range(10)]
    new = [_run(seed + 1000, climb=20) for seed in range(10)]
    found = [
        compare(a, b, tolerance_percent=10, same_load=True) for a, b in zip(old, new, strict=True)
    ]
    assert sum(item.verdict is Change.WORSE for item in found) <= 1
    assert not any(item.steady for item in found)
    assert found[0].overall is not None
    whole = new[0].results.overall
    assert whole is not None
    assert found[0].overall.metrics[1].current == whole.p95


def test_a_short_run_whose_steady_part_is_a_handful_is_still_compared() -> None:
    """A gate on a small test went on working before the climb was left out, and does now."""
    before, after = (_run(seed, climb=20, windows=24, each=8, names=("Pay",)) for seed in (1, 2))
    steady, overall = before.results.steady, before.results.overall
    assert steady is not None and overall is not None
    assert steady.overall.count < 100 < overall.count
    found = compare(before, after, tolerance_percent=100, same_load=True)
    assert (found.steady, found.verdict) == (False, Change.SAME)
    assert found.overall is not None
    assert found.overall.metrics[1].baseline == overall.p95
