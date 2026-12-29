"""One interface, two implementations -- Docker now, Kubernetes with the Helm
chart. The generator image is identical in both; only the launcher differs,
which is what keeps `make dev` honest about production."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class GeneratorSpec:
    run_id: uuid.UUID
    ordinal: int
    image: str
    network: str
    environment: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    # Never None in practice: a generator is the most likely thing here to
    # exhaust a host, and an unbounded one takes the control plane down with
    # it. A pool that says nothing gets the documented default.
    memory_limit: str | None = None
    cpu_limit: float | None = None
    # As Docker writes it, like the memory: 10g.
    disk_limit: str = "10g"


def in_bytes(size: str) -> int:
    return int(size[:-1]) * {"m": 1024**2, "g": 1024**3}[size[-1].lower()]


@dataclass(frozen=True)
class GeneratorHandle:
    ordinal: int
    external_ref: str


@dataclass(frozen=True)
class GeneratorState:
    ordinal: int
    present: bool
    exit_code: int | None = None


@dataclass(frozen=True)
class Egress:
    """Where one run's generators may connect, besides back to the control plane."""

    # Names or addresses. Looked up where the generators are, and again while they
    # run: a load balancer that grows under load is at new addresses.
    hosts: list[str]
    # CIDRs.
    networks: list[str]
    # The API and the object store, as the generators know them, each with its port. What
    # else listens at those addresses is none of a plan's business.
    control: list[tuple[str, int]]


class LimitsNotApplied(Exception):
    """The run must not start. The message is for whoever started it."""


class GeneratorRuntime(Protocol):
    async def provision(self, specs: list[GeneratorSpec]) -> list[GeneratorHandle]: ...

    async def find_by_run(self, run_id: uuid.UUID) -> list[GeneratorHandle]:
        """What this run has, according to the runtime rather than the database.

        Part of the interface rather than a Docker convenience: any runtime has
        the same gap between creating a generator and recording it, and any
        implementation has to be able to close it.
        """
        ...

    async def status(self, handles: list[GeneratorHandle]) -> list[GeneratorState]: ...

    async def limit_egress(
        self, run_id: uuid.UUID, handles: list[GeneratorHandle], egress: Egress
    ) -> None:
        """Let these generators connect to that and to nothing else.

        In place when this returns, which is before the run is told to start. Asked
        again on every tick while it runs, so asking twice costs next to nothing.
        """
        ...

    async def over_disk(self, run_id: uuid.UUID) -> list[int]:
        """The ordinals of those that wrote more than they may. None of them runs any more
        when this returns: a plan's own code can end the agent that would have stopped it.
        """
        ...

    async def teardown(self, handles: list[GeneratorHandle]) -> None: ...
