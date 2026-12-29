"""Two generators, one window, one merged row."""

import pytest

from plimsoll_contracts.metrics import encode_sketch, new_sketch, percentile
from plimsoll_worker.metrics import merge_batch


def _window(ordinal: int, values: list[int], transaction: str = "Browse") -> dict[str, str]:
    sketch = new_sketch()
    for value in values:
        sketch.record_value(value)
    return {
        "runId": "11111111-1111-1111-1111-111111111111",
        "organizationId": "22222222-2222-2222-2222-222222222222",
        "ordinal": str(ordinal),
        "transaction": transaction,
        "windowStart": "2026-08-20T12:00:00+00:00",
        "count": str(len(values)),
        "errorCount": "0",
        "min": str(min(values)),
        "max": str(max(values)),
        "total": str(sum(values)),
        "sketch": encode_sketch(sketch),
    }


def test_two_generators_in_one_window_become_one_row() -> None:
    """Ordinal is deliberately not part of the key: that is the merge."""
    merged = merge_batch([_window(0, [100] * 10), _window(1, [200] * 10)])
    assert len(merged) == 1
    assert merged[0].count == 20
    assert merged[0].minimum == 100
    assert merged[0].maximum == 200


@pytest.mark.parametrize("slow_one", [0, 1, 2])
def test_the_merged_percentile_comes_from_the_merged_distribution(slow_one: int) -> None:
    """Not from any generator's, and not from the average of theirs. Whichever is the slow
    one, and wherever it arrives: a merge that keeps only the first or the last of them is
    right about some of these figures and never about all."""
    values = [100] * 1000, [300] * 1000, [5000] * 1000
    windows = [_window(at, values[(at + slow_one) % 3]) for at in range(3)]
    row = merge_batch(windows)[0]
    told = {rank: percentile(row.sketch, rank) for rank in (33, 50, 66, 67, 95)}
    assert row.sketch.get_total_count() == row.count == 3000
    assert told == pytest.approx({33: 100, 50: 300, 66: 300, 67: 5000, 95: 5000}, rel=0.001)


def test_different_transactions_stay_separate() -> None:
    merged = merge_batch(
        [_window(0, [100], transaction="Browse"), _window(0, [900], transaction="Checkout")]
    )
    assert {row.transaction for row in merged} == {"Browse", "Checkout"}


def test_different_windows_stay_separate() -> None:
    later = _window(0, [100])
    later["windowStart"] = "2026-08-20T12:00:05+00:00"
    merged = merge_batch([_window(0, [100]), later])
    assert len(merged) == 2


def test_errors_are_summed_across_generators() -> None:
    first, second = _window(0, [100]), _window(1, [100])
    first["errorCount"] = "3"
    second["errorCount"] = "4"
    assert merge_batch([first, second])[0].error_count == 7


def test_the_organisation_comes_from_the_message_the_api_stamped() -> None:
    """The API rewrites it from the token before publishing, so by the time a
    row is built the value has already left the agent's control."""
    merged = merge_batch([_window(0, [100])])
    assert str(merged[0].organization_id) == "22222222-2222-2222-2222-222222222222"
