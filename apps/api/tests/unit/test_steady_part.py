"""The load that was asked for, and not the climb to it."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.services.results import enough, side, steady_from
from plimsoll_api.services.sla import Verdict, evaluate
from plimsoll_contracts.metrics import new_sketch, to_bytes
from plimsoll_contracts.performance_tests import SlaMetric, SlaOperator, SlaRuleSpec

T0 = 1_800_000_000


def _row(
    second: int,
    name: str,
    took: int,
    count: int = 10,
    *,
    errors: int = 0,
    began: float | None = None,
) -> Any:
    sketch = new_sketch()
    for _ in range(count):
        sketch.record_value(took)
    at = T0 + second
    tags = {
        "count": count, "errorCount": errors, "min": took, "max": took, "total": took * count,
        "began": began or at, "ended": at + 5,
    }  # fmt: skip
    return SimpleNamespace(
        time=datetime.fromtimestamp(at, UTC), entity_id=name, sketch=to_bytes(sketch), tags=tags
    )


def _rule(entity: str | None, under: float, metric: SlaMetric = SlaMetric.P95) -> SlaRuleSpec:
    return SlaRuleSpec(
        name="r", metric=metric, entity=entity, operator=SlaOperator.LT, threshold=under,
        unit="ms" if metric is SlaMetric.P95 else "ratio",
    )  # fmt: skip


@pytest.mark.parametrize(
    ("ramp", "firsts", "expected"),
    [
        # From the first request, up to the next window's beginning.
        (10, [], 15),
        # Two generators. The second was four seconds later, and so were its users.
        (10, [T0 + 2.0, T0 + 6.0], 20),
        (8, [T0 + 2.0], 10),
        (0, [T0 + 2.0], None),
    ],
)
def test_it_begins_when_the_last_user_is_there(
    ramp: int, firsts: list[float], expected: int | None
) -> None:
    found = steady_from(ramp, firsts, T0 + 2.0)
    assert found == (None if expected is None else T0 + expected)
    assert steady_from(ramp, firsts, None) is None


def _climbing() -> list[Any]:
    """Quick and few while users are added, slow and many once they are there."""
    return [
        *(_row(second, "Pay", 50, errors=5) for second in range(0, 20, 5)),
        *(_row(second, "Pay", 400, 40) for second in range(20, 60, 5)),
        # Each user once, at its beginning, and one that began again.
        *(_row(second, "Sign in", 90) for second in range(0, 20, 5)),
        _row(40, "Sign in", 5000, 1),
    ]


def test_both_are_there_and_the_climb_is_only_in_one() -> None:
    results = side(uuid.uuid4(), _climbing(), T0 + 20).results
    assert results.steady is not None and results.overall is not None
    assert results.total_samples == 40 + 320 + 40 + 1
    assert results.overall.error_count == 20
    steady = results.steady.overall
    assert (steady.count, steady.error_count) == (321, 0)
    # Over its own forty seconds.
    assert steady.throughput == pytest.approx(321 / 40, abs=0.01)
    assert results.steady.left_out_seconds == 20
    assert results.steady.began_at.timestamp() == T0 + 20


def test_a_limit_is_held_against_the_steady_part() -> None:
    """A quick start used to pull a percentile down, and its errors used to break one."""
    results = side(uuid.uuid4(), _climbing(), T0 + 20).results
    said = evaluate(
        [_rule(None, 0.001, SlaMetric.ERROR_RATE), _rule("Pay", 300)], results, degraded=False
    )
    assert [rule.verdict for rule in said.rules] == [Verdict.PASS, Verdict.FAIL]
    assert not any(rule.whole_run for rule in said.rules)


def test_what_happens_only_during_the_climb_is_judged_over_the_whole_run() -> None:
    """Signing in: once for each user. The one that came later is not its percentile."""
    results = side(uuid.uuid4(), _climbing(), T0 + 20).results
    [rule] = evaluate([_rule("Sign in", 100)], results, degraded=False).rules
    assert (rule.verdict, rule.whole_run) == (Verdict.PASS, True)
    assert rule.actual == pytest.approx(90, abs=1)


def test_a_run_that_ends_before_they_are_all_there_is_judged_whole() -> None:
    results = side(uuid.uuid4(), _climbing(), T0 + 600).results
    assert results.steady is None
    assert results.judged() is results
    [rule] = evaluate([_rule("Pay", 300)], results, degraded=False).rules
    assert not rule.whole_run


@pytest.mark.parametrize(
    ("steady", "whole", "expected"),
    [(6, 1194, False), (99, 60_000, False), (100, 60_000, True), (30, 60, True), (29, 60, False)],
)
def test_how_many_may_answer_for_the_rest(steady: int, whole: int, expected: bool) -> None:
    assert enough(steady, whole) is expected


def test_a_handful_after_the_climb_does_not_decide() -> None:
    """A ramp-up nearly as long as its test: slow throughout, and quick for the last six."""
    slow = [_row(second, "Pay", 9000, 100) for second in range(0, 55, 5)]
    results = side(uuid.uuid4(), [*slow, _row(55, "Pay", 50, 6)], T0 + 55).results
    assert results.steady is not None and not results.steady.judged
    assert results.judged() is results
    said = evaluate([_rule(None, 500), _rule("Pay", 500)], results, degraded=False)
    assert said.outcome is Verdict.FAIL
    assert [rule.verdict for rule in said.rules] == [Verdict.FAIL, Verdict.FAIL]
    assert "6 of 1,106 requests came after the last user had started" in said.detail
    # Of a run without limits there is nothing to say about them.
    assert evaluate([], results, degraded=False).detail == ""


def test_the_same_for_one_transaction() -> None:
    """The run has enough, and what the limit is about has not."""
    rows = [
        *(_row(second, "Pay", 9000, 50) for second in range(0, 20, 5)),
        *(_row(second, "Browse", 50, 100) for second in range(0, 60, 5)),
        _row(40, "Pay", 50, 25),
    ]
    results = side(uuid.uuid4(), rows, T0 + 20).results
    assert results.steady is not None and results.steady.judged
    [rule] = evaluate([_rule("Pay", 500)], results, degraded=False).rules
    assert (rule.verdict, rule.whole_run) == (Verdict.FAIL, True)
