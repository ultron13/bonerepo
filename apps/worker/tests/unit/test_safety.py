"""When a target counts as failing. Both mistakes cost something: too eager
throws away a good test, too slow keeps hitting a service that is down."""

from datetime import UTC, datetime, timedelta

import pytest

from plimsoll_worker.safety import (
    ErrorWindow,
    lookback_seconds,
    stop_reason,
    sustained_errors,
)

START = datetime(2026, 12, 25, 8, 0, tzinfo=UTC)


def _windows(*counts: tuple[int, int]) -> list[ErrorWindow]:
    """(requests, errors) for each five seconds in turn."""
    return [
        ErrorWindow(time=START + timedelta(seconds=5 * index), count=count, errors=errors)
        for index, (count, errors) in enumerate(counts)
    ]


BAD, GOOD, HALF, QUIET = (100, 90), (100, 1), (100, 50), (0, 0)


@pytest.mark.parametrize(
    ("windows", "stops"),
    [
        ([BAD] * 6, True),
        ([BAD] * 5, False),
        ([GOOD] * 20 + [BAD] * 6, True),
        # It is answering again, so there is nothing to protect it from.
        ([BAD] * 20 + [GOOD], False),
        # In a row means in a row.
        ([BAD] * 5 + [GOOD] + [BAD] * 5, False),
        # More than half, and this is half.
        ([HALF] * 20, False),
        # Everybody waiting on a timeout is not a recovery.
        ([BAD, BAD, QUIET, QUIET, BAD, BAD], True),
        ([QUIET] * 20, False),
        ([], False),
        # One user having a bad time.
        ([(1, 1)] * 6, False),
        ([(2, 2)] * 6, True),
    ],
)
def test_it_takes_a_long_enough_streak(windows: list[tuple[int, int]], stops: bool) -> None:
    assert bool(sustained_errors(_windows(*windows), percent=50, seconds=30)) is stops


def test_a_short_outage_does_not_outvote_good_service() -> None:
    """Refused connections come back at once, so five seconds of them can be
    most of the requests in the minute."""
    windows = _windows(*[GOOD] * 11, (50_000, 50_000))
    assert sum(w.errors for w in windows) / sum(w.count for w in windows) > 0.9
    assert sustained_errors(windows, percent=50, seconds=30) is None


def test_the_order_they_arrive_in_does_not_matter() -> None:
    windows = _windows(GOOD, *[BAD] * 6)
    assert sustained_errors(windows[::-1], percent=50, seconds=30) == sustained_errors(
        windows, percent=50, seconds=30
    )


@pytest.mark.parametrize("seconds", [10, 30, 31, 3600])
def test_enough_is_read_to_see_the_whole_streak(seconds: int) -> None:
    read = _windows(*[BAD] * (lookback_seconds(seconds) // 5))
    assert sustained_errors(read, percent=50, seconds=seconds)


def test_the_reason_says_what_happened_and_which_setting_did_it() -> None:
    failing = sustained_errors(_windows(*[BAD] * 7), percent=50, seconds=30)
    assert failing is not None
    assert stop_reason(failing, percent=50, seconds=30) == (
        "Stopped early: 90% of requests failed over 35 seconds. "
        "This test stops when more than 50% fail for 30 seconds in a row."
    )
