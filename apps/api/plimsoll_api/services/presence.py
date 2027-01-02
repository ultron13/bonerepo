"""Whether the load was there, window by window. Pure, so every case has a test.

What was measured says nothing of the time in which nothing was. A target that hangs for most
of a run is in its results as one slow answer for each user, and a percentile counts answers
and not minutes. So this goes through the windows that should have something, and not through
those that have.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from plimsoll_contracts.metrics import WINDOW_SECONDS

# A request that takes this many times what is usual for it is held up, and not slow.
HELD_UP = 3
# A plan may pause, and the last pause may be cut off, or be the longest.
PAUSES = 2
# Two people are nothing of a hundred, and most of three.
OF_FEW = 1 / 5


@dataclass(frozen=True)
class Wait:
    """A window with a request that went on after it."""

    at: float
    ended: float
    name: str
    users: Mapping[int, int]


@dataclass(frozen=True)
class Presence:
    """Of one generator, in seconds of the time in which all of its users should be at work."""

    watched: float = 0
    # With fewer users than it was given, and how few that was.
    short: float = 0
    fewest: int | None = None
    # In which nothing came back, and every user waited far longer than is usual.
    held: float = 0
    # At the end, in which there is no result and nobody waited for one.
    nothing: float = 0


def windows(expected: tuple[float, float]) -> range:
    """When each begins that is wholly after the last user came."""
    since, until = expected
    first = math.ceil(since / WINDOW_SECONDS) * WINDOW_SECONDS
    return range(first, math.ceil(until), WINDOW_SECONDS)


def look(
    ordinal: int,
    given: int,
    expected: tuple[float, float],
    there: Mapping[int, int],
    waits: Sequence[Wait],
    usual: Mapping[str, float],
    *,
    may_miss: float,
    may_miss_people: int,
) -> Presence:
    """`there` has the users of each window in which something began, `usual` how long each
    request takes for most of its users, in seconds."""
    if not there:
        # One that does not say how many there are, or that measured nothing.
        return Presence()
    due = windows(expected)
    mine = [wait for wait in waits if ordinal in wait.users]
    # Fewer than it once had, or fewer than it was given: a plan that shares its users out
    # between groups may round some away, and those never were there.
    most = max(there.values())
    short = held = empty = pause = 0
    fewest: int | None = None
    following = 0
    under_way: list[Wait] = []
    for at in due:
        while following < len(mine) and mine[following].at < at:
            under_way.append(mine[following])
            following += 1
        under_way = [wait for wait in under_way if wait.ended > at]
        if at not in there and not under_way:
            empty += 1
            continue
        pause, empty = max(pause, empty), 0
        users = there[at] if at in there else max(wait.users[ordinal] for wait in under_way)
        if users < given and (
            users < (1 - may_miss) * most
            or given - users > max(min(may_miss_people, OF_FEW * given), may_miss * given)
        ):
            short += 1
            fewest = users if fewest is None else min(fewest, users)
        elif at not in there and all(
            wait.ended - wait.at > HELD_UP * usual.get(wait.name, math.inf) for wait in under_way
        ):
            held += 1
    return Presence(
        watched=len(due) * WINDOW_SECONDS,
        short=short * WINDOW_SECONDS,
        fewest=fewest,
        held=held * WINDOW_SECONDS,
        nothing=empty * WINDOW_SECONDS if empty > PAUSES * pause else 0,
    )
