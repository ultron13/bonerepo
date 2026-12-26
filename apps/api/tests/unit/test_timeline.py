"""Points of a chart, from windows whose answer is known."""

import random
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from plimsoll_api.services.timeline import (
    MOST_POINTS,
    MOST_TRANSACTIONS,
    OVERALL,
    _present,
    build,
    step_for,
)
from plimsoll_contracts.metrics import new_sketch, to_bytes

T0 = 1_800_000_000


def _row(second: int, name: str, times: list[int], **tags: Any) -> Any:
    sketch = new_sketch()
    for took in times:
        sketch.record_value(took)
    said = {"count": len(times), "errorCount": 0, "controller": False, **tags}
    return SimpleNamespace(
        time=datetime.fromtimestamp(T0 + second, UTC),
        entity_id=name,
        sketch=to_bytes(sketch),
        tags=said,
    )


def _all(rows: list[Any], step: int = 5, **how: Any) -> dict[str, Any]:
    given = {"groups_count": False, "opening": True, "closing": True, **how}
    return build(rows, step, **given)


@pytest.mark.parametrize(
    ("duration", "step"),
    [(10, 5), (1200, 5), (1201, 10), (3600, 15), (28_800, 120), (604_800, 3600)],
)
def test_a_chart_has_as_many_points_as_a_screen_shows(duration: int, step: int) -> None:
    assert step_for(duration) == step
    assert duration / step <= MOST_POINTS


def test_a_percentile_is_of_everything_in_the_stretch() -> None:
    """Two windows of two transactions. The average of their four would be another."""
    chance = random.Random(1)  # noqa: S311
    parts = [[int(chance.lognormvariate(mu, 0.4)) for _ in range(n)]
             for mu, n in ((3, 500), (6, 20), (4, 200), (7, 5))]  # fmt: skip
    rows = [
        _row(0, "a", parts[0]), _row(0, "b", parts[1]),
        _row(5, "a", parts[2]), _row(5, "b", parts[3]),
    ]  # fmt: skip
    series = _all(rows, step=10)
    everything = sorted(took for part in parts for took in part)
    [point] = series[OVERALL]
    assert point.requests == 725
    assert point.p95 == pytest.approx(everything[int(725 * 0.95)], rel=0.03)
    assert series["b"][0].requests == 25


def test_a_group_is_drawn_under_its_name_and_is_not_a_request() -> None:
    rows = [_row(0, "Pay", [10] * 4), _row(0, "Journey", [900], controller=True)]
    series = _all(rows)
    assert (series[OVERALL][0].requests, series[OVERALL][0].p99) == (4, 10)
    assert series["Journey"][0].p50 == 900
    assert _all(rows[1:], groups_count=True)[OVERALL][0].requests == 1


def test_the_ends_are_as_long_as_they_were() -> None:
    """Ten a second throughout, begun and ended in the middle of a stretch. Divided by a
    whole one, every chart would begin and end in a drop."""
    rows = [
        _row(0, "a", [5] * 20, began=T0 + 3, ended=T0 + 5),
        _row(5, "a", [5] * 50, began=T0 + 5, ended=T0 + 10),
        _row(10, "a", [5] * 10, began=T0 + 10, ended=T0 + 11),
    ]
    rates = [p.throughput for p in _present(_all(rows)[OVERALL], _all(rows)[OVERALL], 5)]
    assert rates == [10, 10, 10]


def test_silence_is_a_point_and_not_a_gap_that_is_drawn_over() -> None:
    rows = [_row(0, "a", [5]), _row(20, "a", [5])]
    whole = _all(rows)[OVERALL]
    shown = _present(whole, whole, 5)
    assert [p.requests for p in shown] == [1, 0, 0, 0, 1]
    assert (shown[1].p95, shown[1].error_rate, shown[1].throughput) == (None, None, 0)


def test_users_are_added_over_generators_and_not_over_transactions() -> None:
    rows = [
        _row(0, "a", [5], users={"0": 10, "1": 7}),
        _row(0, "b", [5], users={"0": 9}),
        # The second has nothing back for a while, and still has its users.
        _row(5, "a", [5], users={"0": 10}),
        _row(300, "a", [5], users={"0": 4}),
    ]
    whole = _all(rows)[OVERALL]
    shown = _present(whole, _all(rows)["b"], 5)
    assert [p.users for p in shown[:3]] == [17, 17, 17]
    # But not for ever.
    assert shown[-1].users == 4
    assert [p.requests for p in shown[:2]] == [1, 0]


def test_older_generators_do_not_say_how_many_users() -> None:
    whole = _all([_row(0, "a", [5])])[OVERALL]
    assert _present(whole, whole, 5)[0].users is None


def test_a_thousand_names_are_counted_and_the_busiest_drawn() -> None:
    rows = [_row(0, f"/item/{i}", [5] * (2 if i > 990 else 1)) for i in range(1000)]
    series = _all(rows)
    assert series[OVERALL][0].requests == 1009
    assert len(series) == MOST_TRANSACTIONS + 1
    assert "/item/999" in series
