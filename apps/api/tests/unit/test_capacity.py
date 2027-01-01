"""When a run says nothing about its target, and how it says that."""

import pytest
from pydantic import ValidationError

from plimsoll_api.services.capacity import Load, doubts, less_than_asked, starved
from plimsoll_api.services.presence import Presence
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


@pytest.mark.parametrize(
    ("lasted", "duration", "early"),
    # An engine that begins takes seconds of its own, and nobody minds a twentieth.
    [(120, 120, False), (115, 120, False), (113, 120, True), (5, 12, True), (None, 120, False)],
)
def test_a_load_that_ended_early(lasted: float | None, duration: float, early: bool) -> None:
    said = less_than_asked([Load(0, 125), Load(1, lasted)], duration)
    assert ("generator 1 after" in said) is early
    assert "generator 0" not in said
    assert ("stop at an error" in said) is early


def test_a_run_that_somebody_stopped_is_not_the_plan_s_doing() -> None:
    said = less_than_asked([Load(0, 20), Load(1, 21)], 120, stopped=True)
    assert said.startswith("The run was stopped after 21 of 120 seconds")
    assert "stop at an error" not in said
    # Asked to, when it was over anyway.
    assert less_than_asked([Load(0, 121)], 120, stopped=True) == ""


@pytest.mark.parametrize(
    ("short", "watched", "fewer"), [(5, 60, False), (10, 60, True), (10, 300, False)]
)
def test_users_who_were_not_there(short: float, watched: float, fewer: bool) -> None:
    there = Presence(watched=watched, short=short, fewest=3)
    said = less_than_asked([Load(2, 300, 100, there)], 300)
    assert ("generator 2 had 3 of its 100 at the fewest" in said) is fewer


@pytest.mark.parametrize(
    ("seconds", "watched", "said"), [(5, 55, False), (10, 55, True), (10, 300, False)]
)
def test_time_that_is_in_no_result(seconds: float, watched: float, said: bool) -> None:
    held = less_than_asked([Load(1, 60, 20, Presence(watched=watched, held=seconds))], 60)
    assert (f"Nothing came back: generator 1 for {seconds:.0f} of" in held) is said
    nothing = less_than_asked([Load(1, 60, 20, Presence(watched=watched, nothing=seconds))], 60)
    assert ("no results of the end: generator 1" in nothing) is said
    # Neither is for the plan to mend.
    assert "stop at an error" not in held + nothing


def test_an_end_without_results_is_said_once() -> None:
    said = less_than_asked([Load(0, 20, 20, Presence(watched=55, nothing=40))], 60)
    assert "ended early: generator 0 after 20 seconds" in said
    assert "no results" not in said


def test_one_that_never_said_what_it_measured() -> None:
    said = less_than_asked([Load(0, 60), Load(1, 60, unfinished=True)], 60)
    assert said.endswith("generator 1 never said what it had measured.")
