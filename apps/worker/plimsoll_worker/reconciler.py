"""What the run needs next, decided from persisted state alone.

The worker is a reconciler rather than a script, and this function is why: a
duplicate delivery, a restarted worker, and a timer tick all arrive here, and
all of them are answered from the same picture. Nothing important lives in
worker memory.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum, auto

from plimsoll_contracts.agent import CONTROL_LOST_SECONDS
from plimsoll_contracts.runs import (
    TERMINAL_GENERATOR_STATUSES,
    TERMINAL_RUN_STATUSES,
    GeneratorStatus,
    RunStatus,
)

# Long enough for an API restart to pass unnoticed: agents reconnect, and a
# deployment in the middle of a run must not fail the run. An agent that cannot
# reach the control plane for as long as this stops its own load.
HEARTBEAT_TIMEOUT = timedelta(seconds=CONTROL_LOST_SECONDS)

# How long a run may stay in each state before it is stuck rather than slow.
ALLOCATING_LIMIT = timedelta(minutes=10)
STARTING_LIMIT = timedelta(minutes=5)
STOPPING_LIMIT = timedelta(minutes=5)
# Past its duration. The agent ends the load on time by itself; this covers
# the upload that follows, and the agent that did not.
OVERRUN_GRACE = timedelta(seconds=90)

# What counts as ready to start: at the line, or already past it.
STARTED_OR_READY = frozenset({GeneratorStatus.READY, GeneratorStatus.RUNNING})


class Decision(Enum):
    PROVISION = auto()
    START = auto()
    MARK_LOST = auto()
    CONTINUE_DEGRADED = auto()
    STOP_OVERRUN = auto()
    STOP_FAILING = auto()
    FAIL = auto()
    FINISH = auto()
    WAIT = auto()
    DONE = auto()


@dataclass(frozen=True)
class GeneratorRow:
    ordinal: int
    status: str
    assigned_users: int
    external_ref: str | None
    last_heartbeat: datetime | None


@dataclass(frozen=True)
class RunView:
    status: str
    generators: list[GeneratorRow]
    now: datetime
    duration_seconds: int
    started_at: datetime | None = None
    max_capacity_loss_percent: int = 10
    degraded: bool = False
    # When the run entered its present status.
    since: datetime | None = None
    # The target has failed most of what it was sent, for long enough.
    target_failing: bool = False
    # When the database was there again, after nobody could write a heartbeat to it.
    back_since: datetime | None = None


def is_silent(generator: GeneratorRow, now: datetime, back_since: datetime | None) -> bool:
    """Silence is what marks a generator lost -- not a closed socket, which a
    healthy agent may reopen. Shared with the applying code so that the row the
    decision was made about is the row that gets written.

    What nobody could write down is no silence, so the time begins again after that."""
    return (
        generator.status not in TERMINAL_GENERATOR_STATUSES
        and generator.last_heartbeat is not None
        and now - max(generator.last_heartbeat, back_since or generator.last_heartbeat)
        > HEARTBEAT_TIMEOUT
    )


def lost_fraction(view: RunView) -> float:
    planned = sum(generator.assigned_users for generator in view.generators)
    if planned == 0:
        return 1.0
    lost = sum(
        generator.assigned_users
        for generator in view.generators
        if generator.status in (GeneratorStatus.LOST, GeneratorStatus.FAILED)
    )
    return lost / planned


def stuck_for(view: RunView, limit: timedelta) -> bool:
    return view.since is not None and view.now - view.since > limit


def failure_reason(view: RunView, details: list[str]) -> str:
    """Said to the person whose run it was, so it names what to look at."""
    if details:
        return "; ".join(sorted(set(details)))
    lost = lost_fraction(view)
    if lost > 0:
        return (
            f"The run lost {lost:.0%} of its virtual users, and its limit is "
            f"{view.max_capacity_loss_percent}%."
        )
    if view.status == RunStatus.STARTING:
        waiting = sum(g.status not in STARTED_OR_READY for g in view.generators)
        return f"{waiting} generator(s) did not become ready in time."
    return "The generators could not be created in time."


def decide(view: RunView) -> Decision:
    if view.status in TERMINAL_RUN_STATUSES:
        return Decision.DONE

    if view.status == RunStatus.QUEUED:
        return Decision.PROVISION

    if view.status == RunStatus.ALLOCATING:
        if stuck_for(view, ALLOCATING_LIMIT):
            return Decision.FAIL
        # A run that reached ALLOCATING and still has an ordinal without a
        # container was abandoned part-way through provisioning. Nothing else
        # moves it on. Provisioning is safe to re-enter: an ordinal that
        # already has one is skipped, and one whose container exists but was
        # never recorded is adopted rather than made twice.
        if any(generator.external_ref is None for generator in view.generators):
            return Decision.PROVISION

    if any(is_silent(generator, view.now, view.back_since) for generator in view.generators):
        return Decision.MARK_LOST

    # Capacity loss is judged as a percentage of planned virtual users, so the
    # same absolute loss means different things to different runs.
    lost = lost_fraction(view)
    if lost > 0 and lost * 100 >= view.max_capacity_loss_percent:
        return Decision.FAIL

    live = [
        generator
        for generator in view.generators
        if generator.status not in TERMINAL_GENERATOR_STATUSES
    ]
    # Before the degraded check, and it has to be: a run that lost a little and
    # whose survivors have all finished is finished, not still degrading.
    if not live:
        return Decision.FINISH

    if lost > 0 and not view.degraded and view.status == RunStatus.RUNNING:
        return Decision.CONTINUE_DEGRADED

    if view.status == RunStatus.RUNNING and view.target_failing:
        return Decision.STOP_FAILING

    if view.status == RunStatus.RUNNING and view.started_at is not None:
        allowed = timedelta(seconds=view.duration_seconds) + OVERRUN_GRACE
        if view.now - view.started_at > allowed:
            return Decision.STOP_OVERRUN

    # The load is over and what it measured is in; a generator that will not
    # leave does not get to keep the run open.
    if view.status == RunStatus.STOPPING and stuck_for(view, STOPPING_LIMIT):
        return Decision.FINISH

    # Ready or beyond. A generator that is already RUNNING got its start from
    # an earlier incarnation of this run -- its container survived a worker
    # that did not -- and requiring exactly READY would wait for a state it has
    # already passed. Short of ready still waits, which is what keeps a
    # staggered start from smearing the ramp.
    if view.status == RunStatus.STARTING and all(
        generator.status in STARTED_OR_READY for generator in live
    ):
        return Decision.START

    # Includes a generator that never said anything at all: it has no
    # heartbeat to go quiet, so silence alone would never catch it.
    if view.status == RunStatus.STARTING and stuck_for(view, STARTING_LIMIT):
        return Decision.FAIL

    return Decision.WAIT
