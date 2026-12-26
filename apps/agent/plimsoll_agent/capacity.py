"""Whether this generator had the processor it needed, or measured its own waiting.

A generator that is held back sends late and reads the clock late, and both look like a
slow target. What tells is not how busy it is on average. The kernel gives a container
its share for each tenth of a second, and one that has used its share waits for the
next: at two fifths of its limit it can double a percentile. So the question is how
often it was made to wait. `docs/adr/0011-when-the-generator-was-the-limit.md` has the
measurements that these figures come from.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from plimsoll_contracts.agent import MOST_STRETCHES, GeneratorHealth, Stretch

CGROUP = Path("/sys/fs/cgroup")

# The part of all tenths of a second that ended with it held at its limit.
HELD_TOO_OFTEN = 0.15
# The part of the time in which something in it was ready to run and did not: other work
# on the same machine, which a limit of its own does not show.
WAITED_TOO_LONG = 0.50
# Of what it may use. Close to it there is nothing left for a burst.
TOO_BUSY = 0.90


@dataclass(frozen=True)
class Reading:
    """Counters, which only ever rise."""

    at: float
    used: float
    periods: int
    held: int
    # Not every kernel says.
    waited: float | None


def _numbers(path: Path) -> dict[str, int]:
    pairs = (line.split() for line in path.read_text().splitlines())
    return {pair[0]: int(pair[1]) for pair in pairs if len(pair) == 2 and pair[1].isdigit()}


def _waited(root: Path) -> float | None:
    try:
        line = (root / "cpu.pressure").read_text().splitlines()[0]
        return int(line.rsplit("total=", 1)[1]) / 1e6
    except (OSError, ValueError, IndexError):
        return None


def read(root: Path = CGROUP) -> Reading | None:
    """This container's own, from either version of control groups, or None where
    there is nothing to read: then nothing is claimed."""
    at = time.monotonic()
    try:
        if (root / "cgroup.controllers").exists():
            said = _numbers(root / "cpu.stat")
            used = said["usage_usec"] / 1e6
        else:
            said = _numbers(root / "cpu" / "cpu.stat")
            used = int((root / "cpuacct" / "cpuacct.usage").read_text()) / 1e9
    except (OSError, ValueError, KeyError):
        return None
    return Reading(at, used, said.get("nr_periods", 0), said.get("nr_throttled", 0), _waited(root))


def processors(root: Path = CGROUP) -> float:
    """How many it may use: its limit, or what the machine has if that is less."""
    here = float(len(os.sched_getaffinity(0)))
    try:
        if (root / "cgroup.controllers").exists():
            quota, period = (root / "cpu.max").read_text().split()
        else:
            quota = (root / "cpu" / "cpu.cfs_quota_us").read_text().strip()
            period = (root / "cpu" / "cpu.cfs_period_us").read_text().strip()
        limit = float(quota) / float(period)
    except (OSError, ValueError, ZeroDivisionError):
        return here
    return min(limit, here) if limit > 0 else here


@dataclass(frozen=True)
class Load:
    cpu: float
    held: float
    waited: float | None

    @property
    def starved(self) -> bool:
        return (
            self.held >= HELD_TOO_OFTEN
            or self.cpu >= TOO_BUSY
            or (self.waited is not None and self.waited >= WAITED_TOO_LONG)
        )


def between(before: Reading, after: Reading, cpus: float) -> Load:
    took = max(after.at - before.at, 1e-6)
    waited = None
    if before.waited is not None and after.waited is not None:
        waited = max(after.waited - before.waited, 0) / took
    return Load(
        cpu=max(after.used - before.used, 0) / took / cpus,
        held=(after.held - before.held) / max(after.periods - before.periods, 1),
        waited=waited,
    )


@dataclass
class Watch:
    """One look after another, from the first request on. What the engine needs to
    start is a great deal, and delays nothing that is measured."""

    root: Path = CGROUP
    _before: Reading | None = None
    _seconds: float = 0
    _starved: float = 0
    _stretches: list[Stretch] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._cpus = processors(self.root)

    def look(self, now: float, *, measuring: bool) -> None:
        """`now` as the control plane has it."""
        before, after = self._before, read(self.root)
        self._before = after
        if before is None or after is None or not measuring:
            return
        took = after.at - before.at
        load = between(before, after, self._cpus)
        self._seconds += took
        if not load.starved:
            return
        self._starved += took
        last = self._stretches[-1] if self._stretches else None
        if last is not None and now - took - last.ended < 1:
            last.ended = now
            last.cpu = max(last.cpu, load.cpu)
            last.held = max(last.held, load.held)
            last.waited = max(last.waited or 0, load.waited or 0)
        elif len(self._stretches) < MOST_STRETCHES:
            self._stretches.append(
                Stretch(
                    began=now - took,
                    ended=now,
                    cpu=load.cpu,
                    held=load.held,
                    waited=load.waited or 0,
                )
            )

    def report(self, clock: dict[str, Any]) -> GeneratorHealth:
        return GeneratorHealth(
            watched_seconds=self._seconds,
            starved_seconds=self._starved,
            stretches=self._stretches,
            **clock,
        )
