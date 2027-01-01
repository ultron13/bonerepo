"""Samples in, one sketch per transaction per window out."""

from dataclasses import replace
from datetime import UTC, datetime

from plimsoll_agent.aggregation import Folder
from plimsoll_agent.jtl import Sample
from plimsoll_contracts.metrics import LONGEST_LABEL, decode_sketch, percentile

BASE = datetime(2026, 8, 20, 12, 0, tzinfo=UTC)


def _sample(offset: float, label: str = "Browse", elapsed: int = 100, ok: bool = True) -> Sample:
    return Sample(
        at=BASE.timestamp() + offset,
        label=label,
        elapsed=elapsed,
        success=ok,
        response_code="200" if ok else "500",
        message="" if ok else "Internal Server Error",
    )


def test_samples_in_one_window_become_one_sketch() -> None:
    folder = Folder(run_id="r", ordinal=0)
    for offset in (0.0, 1.0, 2.0, 3.0, 4.0):
        folder.record(_sample(offset))

    windows = folder.drain(BASE.timestamp() + 30)
    assert len(windows) == 1
    assert windows[0].count == 5
    assert windows[0].transaction == "Browse"


def test_a_new_window_starts_every_five_seconds() -> None:
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(1.0))
    folder.record(_sample(7.0))

    windows = folder.drain(BASE.timestamp() + 30)
    assert len(windows) == 2
    assert {w.count for w in windows} == {1}


def test_transactions_are_kept_apart() -> None:
    """Merging Browse into Checkout would make both numbers meaningless."""
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(0.0, label="Browse", elapsed=100))
    folder.record(_sample(0.0, label="Checkout", elapsed=900))

    windows = {w.transaction: w for w in folder.drain(BASE.timestamp() + 30)}
    assert set(windows) == {"Browse", "Checkout"}
    assert percentile(decode_sketch(windows["Checkout"].sketch), 50) >= 890


def test_errors_are_counted_but_still_timed() -> None:
    """A failed request still took time, and hiding it flatters the result."""
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(0.0, ok=True))
    folder.record(_sample(1.0, ok=False, elapsed=3000))

    window = folder.drain(BASE.timestamp() + 30)[0]
    assert window.count == 2
    assert window.error_count == 1
    assert window.maximum >= 3000


def test_an_open_window_is_not_drained_early() -> None:
    """Draining a window still being written would ship half of it and then
    ship the other half as a second window with the same key."""
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(0.0))
    assert folder.drain(BASE.timestamp() + 1) == []


def test_draining_twice_does_not_repeat_a_window() -> None:
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(0.0))
    assert len(folder.drain(BASE.timestamp() + 30)) == 1
    assert folder.drain(BASE.timestamp() + 30) == []


def test_a_final_drain_takes_the_open_window_too() -> None:
    """The last window of a run has not closed when JMeter stops, and losing
    it would silently drop the end of every test."""
    folder = Folder(run_id="r", ordinal=0)
    folder.record(_sample(0.0))
    assert len(folder.drain(float("inf"))) == 1


def test_a_long_name_fits_the_database_and_stays_itself() -> None:
    folder = Folder(run_id="r", ordinal=0)
    long = "GET /search?q=" + "x" * 400
    for end in ("a", "b", "b"):
        folder.record(_sample(0.0, label=long + end))
    windows = folder.drain_all()
    assert sorted(item.count for item in windows) == [1, 2]
    assert all(len(item.transaction) <= LONGEST_LABEL for item in windows)
    assert folder.recorded == 3


def test_the_most_users_at_once_leave_with_the_window() -> None:
    folder = Folder(run_id="r", ordinal=1)
    for users in (3, 9, None, 7):
        folder.record(Sample(1000.0, "Pay", 5, True, "200", "OK", users=users))
    folder.record(Sample(1000.0, "Old", 5, True, "200", "OK"))
    old, pay = sorted(folder.drain_all(), key=lambda window: window.transaction)
    assert (pay.users, pay.as_message()["users"]) == (9, "9")
    assert (old.users, old.as_message()["users"]) == (None, "")


def test_it_knows_how_many_users_had_come_before_the_load_was_to_end() -> None:
    folder = Folder(run_id="r", ordinal=0, duration_seconds=60)
    for at, user, there in [(100.0, 1, 1), (130.0, 40, 12), (120.0, 25, 13), (161.0, 90, 3)]:
        folder.record(
            Sample(
                at=at,
                label="A",
                elapsed=5,
                success=True,
                response_code="200",
                message="OK",
                users=there,
                user=user,
            )
        )
    # The one that came late was to have come in time.
    assert folder.arrived == 40
    assert folder.users == 3


def _by(folder: Folder, at: float, took: float, users: int, *, aside: bool = False) -> None:
    sample = _sample(at, elapsed=int(took * 1000))
    folder.record(replace(sample, users=users, aside=aside))


def test_what_prepares_a_load_is_none_of_it() -> None:
    """Its time is not the load's, and its one user is not "one of twenty"."""
    folder = Folder(run_id="r", ordinal=0, duration_seconds=60)
    _by(folder, 0, 1, 1, aside=True)
    _by(folder, 15, 1, 20)
    assert folder.first == BASE.timestamp() + 15
    assert [item.users for item in folder.drain_all()] == [0, 20]


def test_users_are_there_until_their_last_answer() -> None:
    """They leave one after another as those come, and JMeter counts who is left."""
    folder = Folder(run_id="r", ordinal=0, duration_seconds=150)
    _by(folder, 0, 25, 20)
    _by(folder, 130, 25, 6)
    _by(folder, 140, 25, 2)
    assert [item.users for item in folder.drain_all()] == [20, 20, 20]
    # Who left before, left.
    folder = Folder(run_id="r", ordinal=0, duration_seconds=150)
    _by(folder, 0, 1, 20)
    _by(folder, 100, 1, 3)
    _by(folder, 140, 12, 3)
    assert [item.users for item in folder.drain_all()] == [20, 3, 3]
