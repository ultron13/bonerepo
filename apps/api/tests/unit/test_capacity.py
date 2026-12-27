"""When a run says nothing about its target, and how it says that."""

import pytest
from pydantic import ValidationError

from plimsoll_api.services.capacity import doubts, starved
from plimsoll_contracts.agent import MOST_STRETCHES, GeneratorHealth, StateReport, Stretch

FIRST = Stretch(began=1_800_000_000, ended=1_800_000_025, cpu=1, held=0.9)


@pytest.mark.parametrize(
    ("short", "of", "expected"),
    [(5, 10, False), (10, 15, True), (10, 200, True), (10, 201, False), (1000, 28_800, False)],
)
def test_how_much_is_too_much(short: float, of: float, expected: bool) -> None:
    assert starved(GeneratorHealth(watched_seconds=of, starved_seconds=short)) is expected


def test_it_names_the_generator_and_when() -> None:
    health = GeneratorHealth(watched_seconds=60, starved_seconds=25, stretches=[FIRST])
    said = doubts([(0, GeneratorHealth(watched_seconds=60)), (2, health), (3, None)])
    assert "generator 2 for 25 of 60 seconds, 08:00:00 to 08:00:25 UTC." in said
    assert "generator 0" not in said
    assert "generator 3" not in said


def test_a_hundred_generators_are_not_a_hundred_lines() -> None:
    health = GeneratorHealth(watched_seconds=60, starved_seconds=60)
    said = doubts([(i, health) for i in range(100)])
    assert "generator 2 for" in said
    assert "generator 3 for" not in said
    assert "and 97 more" in said


def test_a_clock_that_was_corrected_is_no_doubt_and_one_that_was_changed_is() -> None:
    assert doubts([(0, GeneratorHealth(clock_correction=-7200, clock_moved=1.5))]) == ""
    said = doubts([(1, GeneratorHealth(clock_moved=12))])
    assert "A clock was changed during the run: generator 1 by 12 seconds." in said


@pytest.mark.parametrize(
    "health",
    [
        {"starved_seconds": float("nan")},
        {"clock_correction": float("inf")},
        {"stretches": [{"began": 1e300, "ended": 1, "cpu": 0, "held": 0}]},
        {"stretches": [FIRST.model_dump()] * (MOST_STRETCHES + 1)},
    ],
)
def test_a_generator_cannot_say_nonsense(health: dict[str, object]) -> None:
    """It is outside the trust boundary, and what it says is stored."""
    with pytest.raises(ValidationError):
        StateReport.model_validate({"state": "RUNNING", "health": health})


@pytest.mark.parametrize(
    ("planned", "made", "expected"),
    [(0, 0, False), (10, 5, False), (10, 4, True), (1000, 950, False), (1000, 949, True)],
)
def test_a_rate_that_was_not_sent_is_said(planned: int, made: int, expected: bool) -> None:
    said = doubts([(1, GeneratorHealth(arrivals_planned=planned, arrivals_made=made))])
    assert bool(said) is expected
    if expected:
        assert f"generator 1 started {made} of {planned:,} users in time" in said
