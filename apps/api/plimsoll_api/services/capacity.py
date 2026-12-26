"""Whether a run measured its target or its own generators. Pure, so every case has a test."""

from __future__ import annotations

from datetime import UTC, datetime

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
