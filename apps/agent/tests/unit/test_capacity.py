"""When a generator measured its own waiting. The figures are those of ADR-0011: a target
that always took 50 ms, and what was read of it."""

from pathlib import Path

import pytest

from plimsoll_agent import capacity
from plimsoll_agent.capacity import Load, Reading, Watch, between, processors, read
from plimsoll_contracts.agent import MOST_STRETCHES


@pytest.mark.parametrize(
    ("cpu", "held", "waited", "read_as_ms", "starved"),
    [
        (0.18, 0.00, None, 51, False),
        (0.62, 0.06, None, 53, False),
        (0.39, 0.10, None, 51, False),
        (0.39, 0.12, None, 53, False),
        (0.48, 0.18, None, 87, True),
        # Two fifths of its limit, and nearly double.
        (0.41, 0.24, None, 97, True),
        (0.59, 0.32, None, 99, True),
        (0.95, 0.62, None, 111, True),
        (1.00, 1.00, None, 498, True),
        # The machine was full of others' work, and it had its turn all the same.
        (0.15, 0.00, 0.23, 53, False),
        (0.23, 0.00, 0.19, 51, False),
        # And here it did not.
        (0.71, 0.00, 0.73, 61, True),
    ],
)
def test_what_is_starved_is_what_read_wrong(
    cpu: float, held: float, waited: float | None, read_as_ms: int, starved: bool
) -> None:
    assert Load(cpu, held, waited).starved is starved, read_as_ms


def _v2(root: Path, *, used: float, periods: int, held: int, waited: float = 0) -> None:
    (root / "cgroup.controllers").write_text("cpu\n")
    (root / "cpu.max").write_text("50000 100000\n")
    (root / "cpu.stat").write_text(
        f"usage_usec {int(used * 1e6)}\nuser_usec 1\nnr_periods {periods}\n"
        f"nr_throttled {held}\nthrottled_usec 9\n"
    )
    (root / "cpu.pressure").write_text(
        f"some avg10=0.00 avg60=0.00 avg300=0.00 total={int(waited * 1e6)}\nfull total=0\n"
    )


def test_both_versions_of_control_groups_are_read(tmp_path: Path) -> None:
    new, old = tmp_path / "new", tmp_path / "old"
    for path in (new, old / "cpu", old / "cpuacct"):
        path.mkdir(parents=True)
    _v2(new, used=1.5, periods=40, held=7, waited=2)
    (old / "cpu" / "cpu.stat").write_text("nr_periods 40\nnr_throttled 7\nthrottled_time 1\n")
    (old / "cpu" / "cpu.cfs_quota_us").write_text("50000\n")
    (old / "cpu" / "cpu.cfs_period_us").write_text("100000\n")
    (old / "cpuacct" / "cpuacct.usage").write_text("1500000000\n")
    for root, waited in ((new, 2.0), (old, None)):
        found = read(root)
        assert found is not None
        assert (found.used, found.periods, found.held, found.waited) == (1.5, 40, 7, waited)
        assert processors(root) == 0.5


@pytest.mark.parametrize("limit", ["max 100000\n", "", "nonsense"])
def test_without_a_limit_it_has_the_machine(tmp_path: Path, limit: str) -> None:
    _v2(tmp_path, used=0, periods=0, held=0)
    (tmp_path / "cpu.max").write_text(limit)
    assert processors(tmp_path) >= 1


def test_where_nothing_can_be_read_nothing_is_claimed(tmp_path: Path) -> None:
    watch = Watch(tmp_path)
    for at in range(3):
        watch.look(1000.0 + at, measuring=True)
    said = watch.report({})
    assert (said.watched_seconds, said.starved_seconds, said.stretches) == (0, 0, [])


def test_a_share_is_of_what_it_may_use() -> None:
    load = between(Reading(0, 10, 100, 10, 1), Reading(5, 11.25, 150, 20, 2), cpus=0.5)
    assert (load.cpu, load.held, load.waited) == (0.5, 0.2, 0.2)


def test_it_says_when_and_leaves_out_what_came_before_the_first_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Five seconds each. The first is the engine starting, flat out.
    shares = [1.0, 0.1, 0.95, 1.0, 0.1, 1.0]
    readings, used = [Reading(0, 0, 0, 0, None)], 0.0
    for index, share in enumerate(shares, start=1):
        used += share * 5
        readings.append(Reading(index * 5, used, index * 50, 0, None))
    monkeypatch.setattr(capacity, "processors", lambda root: 1.0)
    monkeypatch.setattr(capacity, "read", lambda root: readings.pop(0))
    watch = Watch()
    for index in range(len(shares) + 1):
        watch.look(1000.0 + index * 5, measuring=index >= 2)
    said = watch.report({"clock_correction": 3.0})
    assert (said.watched_seconds, said.starved_seconds) == (25, 15)
    assert [(s.began, s.ended) for s in said.stretches] == [(1010, 1020), (1025, 1030)]
    assert said.stretches[0].cpu == 1.0
    assert said.clock_correction == 3.0


def test_many_stretches_are_counted_and_not_all_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    readings = [Reading(i, float((i + 1) // 2), 0, 0, None) for i in range(101)]
    monkeypatch.setattr(capacity, "processors", lambda root: 1.0)
    monkeypatch.setattr(capacity, "read", lambda root: readings.pop(0))
    watch = Watch()
    for index in range(101):
        watch.look(1000.0 + index * 2, measuring=True)
    said = watch.report({})
    assert said.starved_seconds == 50
    assert len(said.stretches) == MOST_STRETCHES
