"""A generator's clock is wrong. Its results are not."""

import pytest

from plimsoll_agent.clock import Clock


@pytest.fixture
def local(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """What time this generator thinks it is."""
    at = [1000.0]
    monkeypatch.setattr("plimsoll_agent.clock.time.time", lambda: at[0])
    return at


def test_an_hour_behind_is_corrected(local: list[float]) -> None:
    clock = Clock()
    clock.heard(4600.0, 0.2)
    clock.settle()
    assert clock.correction == pytest.approx(3600.1)
    assert clock.now() == pytest.approx(4600.1)


@pytest.mark.parametrize(("server", "took"), [(1000.3, 0.1), (999.2, 0.1), (1002.0, 5.0)])
def test_what_may_be_the_network_is_left_alone(
    local: list[float], server: float, took: float
) -> None:
    clock = Clock()
    clock.heard(server, took)
    clock.settle()
    assert clock.correction == 0


def test_the_quickest_answer_is_believed(local: list[float]) -> None:
    clock = Clock()
    for server, took in ((1050.0, 3.0), (1040.0, 0.0), (1060.0, 9.0)):
        clock.heard(server, took)
    clock.settle()
    assert clock.correction == 40


def test_one_that_is_changed_on_the_way_says_so_and_keeps_its_correction(
    local: list[float],
) -> None:
    clock = Clock()
    clock.heard(1100.0, 0.0)
    clock.settle()
    clock.heard(1100.0, 0.0)
    # Set right by somebody while the run goes on, and an answer that took too long.
    local[0] = 1110.0
    clock.heard(1110.0, 0.0)
    clock.heard(5000.0, 8.0)
    assert clock.report() == {"clock_correction": 100.0, "clock_moved": 100.0}


def test_an_older_control_plane_does_not_say_and_nothing_is_changed() -> None:
    clock = Clock()
    clock.settle()
    assert clock.report() == {"clock_correction": 0.0, "clock_moved": 0.0}
