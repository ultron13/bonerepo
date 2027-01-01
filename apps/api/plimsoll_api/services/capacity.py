"""Whether a run measured its target or its own generators. Pure, so every case has a test."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from plimsoll_api.services.presence import Presence
from plimsoll_contracts.agent import GeneratorHealth

# One pause is not a verdict on eight hours, and a twentieth of the time is what a 95th
# percentile leaves out.
STARVED_SECONDS = 10
STARVED_SHARE = 0.05
# What every clock drifts by in a long day is less, and a window is five seconds.
CLOCK_MOVED_SECONDS = 2.0
NAMED = 3
# Of the users who were to arrive. A rate that was not sent is not a rate that was held.
MISSED_SHARE = 0.05
MISSED = 5
# An engine is there a little longer than its load, because it has to begin.
EARLY_SECONDS = 5
EARLY_SHARE = 0.05
# Of the users that a generator was given.
GONE_SHARE = 0.05
GONE = 2


def _at(moment: float) -> str:
    return datetime.fromtimestamp(moment, UTC).strftime("%H:%M:%S")


def _joined(said: list[str]) -> str:
    more = len(said) - NAMED
    return "; ".join(said[:NAMED]) + (f"; and {more} more" if more > 0 else "")


def starved(health: GeneratorHealth) -> bool:
    return (
        health.starved_seconds >= STARVED_SECONDS
        and health.starved_seconds >= STARVED_SHARE * health.watched_seconds
    )


def behind(health: GeneratorHealth) -> bool:
    missed = health.arrivals_planned - health.arrivals_made
    return missed > max(MISSED, MISSED_SHARE * health.arrivals_planned)


def _when(health: GeneratorHealth) -> str:
    if not health.stretches:
        return ""
    first = health.stretches[0]
    if len(health.stretches) == 1:
        return f", {_at(first.began)} to {_at(first.ended)} UTC"
    return f", the first time at {_at(first.began)} UTC"


def doubts(generators: list[tuple[int, GeneratorHealth | None]]) -> str:
    """Why these results may be the generators' own, or nothing. A generator that said
    nothing is older than this, or was lost, which is told apart elsewhere."""
    short, moved, late = [], [], []
    for ordinal, health in generators:
        if health is None:
            continue
        if starved(health):
            short.append(
                f"generator {ordinal} for {health.starved_seconds:.0f} of "
                f"{health.watched_seconds:.0f} seconds{_when(health)}"
            )
        if behind(health):
            late.append(
                f"generator {ordinal} started {health.arrivals_made:,} of "
                f"{health.arrivals_planned:,} users in time"
            )
        if health.clock_moved > CLOCK_MOVED_SECONDS:
            moved.append(f"generator {ordinal} by {health.clock_moved:.0f} seconds")
    said = []
    if short:
        said.append(
            f"Too little processor: {_joined(short)}. Part of what was measured is the "
            "generator's own waiting. Use more generators, or give them a higher CPU limit."
        )
    if late:
        said.append(
            f"The rate was not held: {_joined(late)}. The target was sent less than was "
            "asked. Use more generators."
        )
    if moved:
        said.append(
            f"A clock was changed during the run: {_joined(moved)}. When things happened, "
            "and how many a second, cannot be told."
        )
    return " ".join(said)


@dataclass(frozen=True)
class Load:
    """What one generator sent, against what it was given."""

    ordinal: int
    # Until its engine was gone. None when nobody knows.
    lasted: float | None
    users: int = 0
    presence: Presence = field(default_factory=Presence)
    # It never said what it measured, though the run had to be ended without it.
    unfinished: bool = False


def _much(seconds: float, watched: float) -> bool:
    return seconds >= STARVED_SECONDS and seconds >= STARVED_SHARE * watched


def _for(loads: Sequence[Load], seconds: Callable[[Load], float]) -> str:
    return _joined(
        [
            f"generator {i.ordinal} for {seconds(i):.0f} of {i.presence.watched:.0f} seconds"
            for i in loads
        ]
    )


def less_than_asked(loads: Sequence[Load], duration: float, *, stopped: bool = False) -> str:
    """How the load fell short of the one that was asked for, or nothing.

    A target that was asked for less looks better for it, and nothing in its figures says so.
    Worst with users who leave at an error: the more of them fail, the less it has to do.
    """
    ended = [
        load
        for load in loads
        if load.lasted is not None
        and duration - load.lasted > max(EARLY_SECONDS, EARLY_SHARE * duration)
    ]
    if ended and stopped:
        lasted = max(load.lasted or 0 for load in ended)
        return (
            f"The run was stopped after {lasted:.0f} of {duration:.0f} seconds, so it does not "
            "show that the load asked for was held."
        )
    said = []
    if ended:
        said.append(
            f"The load was to last {duration:.0f} seconds and ended early: "
            + _joined([f"generator {i.ordinal} after {i.lasted:.0f} seconds" for i in ended])
            + "."
        )
    fewer = [load for load in loads if _much(load.presence.short, load.presence.watched)]
    if fewer:
        said.append(
            "There were fewer users than asked: "
            + _joined(
                [
                    f"generator {i.ordinal} had {i.presence.fewest:,} of its {i.users:,} at the "
                    f"fewest, and too few for {i.presence.short:.0f} of "
                    f"{i.presence.watched:.0f} seconds"
                    for i in fewer
                ]
            )
            + "."
        )
    if said:
        said.append(
            "Look in the plan for users who stop at an error, data that runs out, or a set "
            "number of loops."
        )
    if held := [load for load in loads if _much(load.presence.held, load.presence.watched)]:
        said.append(
            f"Nothing came back: {_for(held, lambda load: load.presence.held)}. Every user was "
            "waiting, far longer than is usual for what they had asked for. A percentile counts "
            "answers and not time, so the limits do not show it."
        )
    if nothing := [
        load
        for load in loads
        if load not in ended and _much(load.presence.nothing, load.presence.watched)
    ]:
        said.append(
            "There are no results of the end: "
            f"{_for(nothing, lambda load: load.presence.nothing)}. "
            "Either its load was over, or its results could not be written. Look at its disk."
        )
    if unfinished := [load for load in loads if load.unfinished]:
        said.append(
            "Nobody knows whether the results are whole: "
            + _joined([f"generator {load.ordinal}" for load in unfinished])
            + " never said what it had measured."
        )
    return " ".join(said)
