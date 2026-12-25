"""When a schedule is next due. Pure: the time is given, never asked for."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from itertools import islice, pairwise
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cronsim import CronSim, CronSimError

# Closer together, one is not over when the next is due. It is also what a stray "*"
# in the first field asks for.
SHORTEST = timedelta(minutes=5)
LOOKED_AT = 60


class BadSchedule(ValueError):
    """Said to whoever wrote it."""


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
        raise BadSchedule(f"{name!r} is not a time zone, such as Europe/Berlin.") from exc


def _after(cron: str, timezone: str, now: datetime) -> Iterator[datetime]:
    if len(cron.split()) != 5:
        raise BadSchedule(
            "Give five fields: minute, hour, day of the month, month, day of the week."
        )
    try:
        return CronSim(cron, now.astimezone(zone(timezone)))
    except CronSimError as exc:
        raise BadSchedule(f"{cron!r} is not a schedule: {exc}.") from exc


def upcoming(cron: str, timezone: str, now: datetime, count: int = 1) -> list[datetime]:
    """Strictly later than `now`. Fewer than asked, when there are no more."""
    return list(islice(_after(cron, timezone, now), count))


def check(cron: str, timezone: str, now: datetime) -> None:
    due = upcoming(cron, timezone, now, LOOKED_AT)
    if not due:
        raise BadSchedule(f"{cron!r} never happens.")
    # As moments and not as what a clock shows, which goes back once a year.
    if any(
        later.timestamp() - earlier.timestamp() < SHORTEST.total_seconds()
        for earlier, later in pairwise(due)
    ):
        raise BadSchedule("Runs have to be at least five minutes apart.")
