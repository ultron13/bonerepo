"""What is not in the results of a run, and what it says of the run."""

import pytest

from plimsoll_api.services.presence import Presence, Wait, look

# Seconds of a minute of load, without the last five.
MINUTE = (0.0, 55.0)
FAST = {"Browse": 0.05}


def _there(*stretches: tuple[int, int, int]) -> dict[int, int]:
    return {at: users for first, last, users in stretches for at in range(first, last, 5)}


def _look(
    there: dict[int, int],
    waits: tuple[Wait, ...] = (),
    usual: dict[str, float] = FAST,
    given: int = 20,
    expected: tuple[float, float] = MINUTE,
) -> Presence:
    return look(0, given, expected, there, waits, usual, may_miss=0.05, may_miss_people=2)


def test_all_of_them_all_the_time() -> None:
    assert _look(_there((0, 60, 20))) == Presence(watched=55)


@pytest.mark.parametrize("ended", [58.0, 60.4])
def test_a_target_that_hangs_and_then_answers(ended: float) -> None:
    """Everybody is there, and there is nothing of 40 seconds: one slow answer each."""
    found = _look(_there((0, 15, 20)), (Wait(10, ended, "Browse", {0: 20}),))
    assert found == Presence(watched=55, held=40)


def test_it_may_hang_more_than_once() -> None:
    there = _there((0, 10, 20), (25, 30, 20), (45, 60, 20))
    waits = (Wait(5, 25.2, "Browse", {0: 20}), Wait(25, 45.1, "Browse", {0: 20}))
    assert _look(there, waits).held == 30


def test_slow_is_not_held_up() -> None:
    """Twenty users at once, with requests that always take 25 seconds."""
    there = {at: 20 for at in range(0, 150, 25)}
    waits = tuple(Wait(at, at + 25.1, "Report", {0: 20}) for at in range(0, 150, 25))
    found = _look(there, waits, {"Report": 25.0}, expected=(0, 145))
    assert found == Presence(watched=145)
    # Nor is the long one of a plan that has quick ones too.
    long = (Wait(0, 24, "Report", {0: 1}), Wait(25, 49, "Report", {0: 1}))
    assert _look({0: 1, 25: 1, 50: 1}, long, {**FAST, "Report": 24}, given=1).held == 0


def test_a_plan_that_pauses() -> None:
    """One user who comes every twenty seconds. Nobody waits for anything."""
    assert _look({0: 1, 20: 1, 40: 1}, given=1) == Presence(watched=55)
    assert _look({0: 1, 20: 1}, given=1).nothing == 0


def test_results_that_end_before_the_load_does() -> None:
    assert _look(_there((0, 15, 20))) == Presence(watched=55, nothing=40)


def test_one_that_cleans_up_is_none_of_the_load() -> None:
    """The load was over after fifteen seconds, and a request of another kind goes on."""
    there = {**_there((0, 15, 20)), 15: 0}
    found = _look(there, (Wait(15, 60, "Clean up", {0: 0}),), {**FAST, "Clean up": 45.0})
    assert found == Presence(watched=55, short=40, fewest=0)


def test_each_generator_by_itself() -> None:
    """Another one waits. This one has nothing."""
    found = _look(_there((0, 15, 20)), (Wait(10, 58, "Browse", {1: 20}),))
    assert (found.held, found.nothing) == (0, 40)


def test_an_older_generator_does_not_say_who_was_there() -> None:
    assert _look({}) == Presence()


@pytest.mark.parametrize(
    ("given", "came", "enough"),
    [(3, 1, False), (4, 2, False), (4, 3, False), (5, 4, True), (10, 8, True), (10, 7, False)],
)
def test_few_users_may_not_miss_most_of_themselves(given: int, came: int, enough: bool) -> None:
    """Two may be missing, since plans round. One of three was a PASS for that."""
    found = _look(_there((0, 60, came)), given=given)
    assert found == (Presence(watched=55) if enough else Presence(55, short=55, fewest=came))
