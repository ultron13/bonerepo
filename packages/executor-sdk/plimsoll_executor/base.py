"""The executor interface.

ADR-0006 is explicit that this exists from day one but is validated with one
real implementation rather than designed against a hypothetical second. Keep it
that way: nothing here should be shaped by a k6 that does not exist yet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Protocol


class Outcome(Enum):
    COMPLETED = auto()
    FAILED = auto()
    # More users were under way at once than it may have.
    CROWDED = auto()
    # Ended by force when it should have been over, with users who still waited for an
    # answer. Everything that was answered is in its results.
    UNANSWERED = auto()
    # It had written nearly as much as it may.
    FULL = auto()
    # The machine had hardly any room left, whoever took it.
    NO_ROOM = auto()


@dataclass(frozen=True)
class Stage:
    """Users who arrive, so many a second, for so long."""

    seconds: int
    per_second: float
    # To its rate over the whole stage, and not at once.
    ramped: bool = False


@dataclass(frozen=True)
class ExecutionContext:
    plan_path: Path
    working_directory: Path
    output_directory: Path
    threads: int
    ramp_up_seconds: int
    duration_seconds: int
    # Load as a rate. Then `threads` is the most who may be under way at once.
    arrivals: tuple[Stage, ...] = ()
    # How much may be on the disk before it is stopped. None is no limit.
    most_on_disk: int | None = None
    # Resolved values, held in memory only. They are not in `command`, which a
    # process list shows and an engine may log: see `private_input`.
    variables: dict[str, str] = field(default_factory=dict)


class Executor(Protocol):
    def command(self, context: ExecutionContext, private: str) -> list[str]:
        """`private` is a path the engine reads once, holding `private_input`."""
        ...

    def private_input(self, context: ExecutionContext) -> bytes: ...

    def artifacts(self, context: ExecutionContext) -> list[Path]: ...

    def interpret(self, exit_code: int) -> Outcome: ...
