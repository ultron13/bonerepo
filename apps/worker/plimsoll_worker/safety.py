"""When to stop loading a target that has stopped answering.

Pure, like the reconciler it informs: the windows come from the database, so a
worker that takes the run over sees the same streak the last one did.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from plimsoll_contracts.metrics import WINDOW_SECONDS

# Fewer than this is one unlucky user, not a target in trouble.
MIN_REQUESTS = 10


@dataclass(frozen=True)
class ErrorWindow:
    """Every request that started in one window, from every generator."""

    time: datetime
    count: int
    errors: int


@dataclass(frozen=True)
class Failing:
    seconds: int
    requests: int
    errors: int

    @property
    def rate(self) -> float:
        return self.errors / self.requests


def lookback_seconds(seconds: int) -> int:
    """How far back to read: the streak that matters, and a little over."""
    return seconds + 4 * WINDOW_SECONDS


def sustained_errors(windows: list[ErrorWindow], *, percent: int, seconds: int) -> Failing | None:
    """The streak of bad windows that is still going, if it is long enough.

    Window by window, and never the average over the period. A target that
    refuses connections fails far faster than it answers, so a five-second
    outage would outvote a minute of good service.

    A window with no requests neither proves anything nor ends the streak.
    """
    streak = []
    for window in sorted(windows, key=lambda item: item.time, reverse=True):
        if window.count == 0:
            continue
        if window.errors * 100 <= percent * window.count:
            break
        streak.append(window)
    if not streak:
        return None
    lasted = int((streak[0].time - streak[-1].time).total_seconds()) + WINDOW_SECONDS
    requests = sum(window.count for window in streak)
    if lasted < seconds or requests < MIN_REQUESTS:
        return None
    return Failing(
        seconds=lasted, requests=requests, errors=sum(window.errors for window in streak)
    )


def stop_reason(failing: Failing, *, percent: int, seconds: int) -> str:
    return (
        f"Stopped early: {failing.rate:.0%} of requests failed over {failing.seconds} seconds. "
        f"This test stops when more than {percent}% fail for {seconds} seconds in a row."
    )
