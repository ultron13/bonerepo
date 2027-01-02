"""Generators as sibling containers, created through the mounted socket.

The socket is root-equivalent on the host, which is why it is mounted into the
worker and nowhere else. Docker-in-Docker would need privileges too, and buys
nothing here.

The SDK is synchronous, so every call crosses into a thread rather than
blocking the loop that is also serving heartbeats.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import sys
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, cast

import docker
from docker.errors import APIError, DockerException, ImageNotFound, NotFound
from docker.types import LogConfig

from plimsoll_api.config import get_settings
from plimsoll_worker.guard import READY
from plimsoll_worker.runtime.base import (
    Egress,
    GeneratorHandle,
    GeneratorSpec,
    GeneratorState,
    LimitsNotApplied,
    in_bytes,
)

# Room for the JVM heap the agent asks for -- one gigabyte by default -- plus
# JMeter's own overhead and the sample buffer, with headroom. A pool driving
# more virtual users per generator raises this alongside the heap; raising one
# without the other is how a generator gets killed mid-run.
DEFAULT_MEMORY_LIMIT = "2g"
DEFAULT_CPU_LIMIT = 2.0
PIDS_LIMIT = 16_384

logger = logging.getLogger("plimsoll.worker")

RUN_LABEL = "plimsoll.run"
ORDINAL_LABEL = "plimsoll.ordinal"
# On the container that keeps a generator to its targets: which one.
GUARD_LABEL = "plimsoll.guards"
GUARD_SECONDS = 60
# On a generator: how much it may write, in bytes.
DISK_LABEL = "plimsoll.disk"


def _stands(guard: Any, asked: str) -> bool:
    return (
        guard.status == "running"
        and f"PLIMSOLL_GUARD={asked}" in (guard.attrs["Config"].get("Env") or [])
        and READY in guard.logs().decode(errors="replace").splitlines()
    )


def _name(spec: GeneratorSpec) -> str:
    return f"plimsoll-gen-{spec.run_id}-{spec.ordinal}"


async def _to_its_end[T](call: Callable[[], T]) -> T:
    """In a thread, which nobody can stop. Whoever is told to stop waits for it: a worker
    that has let go of a run must not go on making its generators."""
    under_way = asyncio.ensure_future(asyncio.to_thread(call))
    try:
        return await asyncio.shield(under_way)
    except asyncio.CancelledError:
        if not under_way.done():
            await asyncio.wait({under_way})
        raise


class DockerRuntime:
    def __init__(self) -> None:
        self._client = docker.from_env()
        self._guarded: set[uuid.UUID] = set()

    def _create(self, spec: GeneratorSpec) -> str:
        try:
            return self._begin(spec)
        except DockerException as exc:
            # Made and not started, it would hold the name, and look like one that runs.
            # When the name was taken it is somebody else's, and stays.
            if not (isinstance(exc, APIError) and exc.status_code == 409):
                with contextlib.suppress(DockerException):
                    self._client.containers.get(_name(spec)).remove(force=True)
            raise

    def _begin(self, spec: GeneratorSpec) -> str:
        container = self._client.containers.run(
            spec.image,
            detach=True,
            name=_name(spec),
            network=spec.network,
            environment=spec.environment,
            # The run and the ordinal both, so a container can be traced back
            # to the row that should describe it without parsing its name.
            labels={
                **spec.labels,
                RUN_LABEL: str(spec.run_id),
                ORDINAL_LABEL: str(spec.ordinal),
                DISK_LABEL: str(in_bytes(spec.disk_limit)),
            },
            # Invariant 6. A lost generator is capacity loss and must surface as
            # such, never be papered over by a restart. Docker documents "no" as
            # the name that disables restarting; the stubs list only the names
            # that enable it, so the cast covers a stub gap, not a wrong value.
            restart_policy=cast("Any", {"Name": "no"}),
            # Bounded either way. An unbounded generator that grows into
            # the host kills the worker, the API and the database -- the
            # control plane killed by the thing it was controlling. One that
            # runs out of its own memory is capacity loss, which a run already
            # knows how to report.
            mem_limit=spec.memory_limit or DEFAULT_MEMORY_LIMIT,
            nano_cpus=int((spec.cpu_limit or DEFAULT_CPU_LIMIT) * 1_000_000_000),
            # It runs a stranger's plan, and a plan can run code. It needs no
            # privilege to send requests, so it is left with none.
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            # JMeter uses a thread for each virtual user, and threads count.
            pids_limit=PIDS_LIMIT,
            # Its log is read when it fails, and must not fill the disk before.
            log_config=LogConfig(
                type=LogConfig.types.JSON, config={"max-size": "10m", "max-file": "2"}
            ),
        )
        return str(container.id)

    async def provision(self, specs: list[GeneratorSpec]) -> list[GeneratorHandle]:
        """All of them or none of them.

        A half-provisioned run is worse than a failed one: the containers that
        were created carry no database row yet, so nothing downstream knows to
        reap them and they outlive the run that wanted them.
        """
        handles: list[GeneratorHandle] = []
        try:
            for spec in specs:
                reference = await _to_its_end(partial(self._create, spec))
                handles.append(GeneratorHandle(ordinal=spec.ordinal, external_ref=reference))
        except Exception:
            await self.teardown(handles)
            raise
        return handles

    def _find(self, run_id: uuid.UUID) -> list[GeneratorHandle]:
        containers = self._client.containers.list(
            all=True, filters={"label": f"{RUN_LABEL}={run_id}"}
        )
        found = []
        for container in containers:
            ordinal = container.labels.get(ORDINAL_LABEL)
            if ordinal is None:
                continue
            found.append(GeneratorHandle(ordinal=int(ordinal), external_ref=str(container.id)))
        return sorted(found, key=lambda handle: handle.ordinal)

    async def find_by_run(self, run_id: uuid.UUID) -> list[GeneratorHandle]:
        """What this run actually has, asked of the runtime rather than the
        database.

        The two disagree exactly when it matters: a worker that died between
        creating a container and recording it leaves one the database has never
        heard of. Nothing reaps it, and because names are deterministic, the
        next attempt collides with it and the run cannot recover either.
        """
        return await asyncio.to_thread(self._find, run_id)

    def _abandoned(self, older_than: timedelta) -> list[GeneratorHandle]:
        cutoff = datetime.now(UTC) - older_than
        found = []
        for container in self._client.containers.list(all=True, filters={"label": RUN_LABEL}):
            if container.status in ("created", "running", "restarting", "paused"):
                # Never a live generator. A run that is still going is the
                # reconciler's to end, not this.
                continue
            finished = (container.attrs.get("State") or {}).get("FinishedAt") or ""
            try:
                ended = datetime.fromisoformat(finished.replace("Z", "+00:00"))
            except ValueError:
                continue
            if ended < cutoff:
                found.append(
                    GeneratorHandle(
                        ordinal=int(container.labels.get(ORDINAL_LABEL) or 0),
                        external_ref=str(container.id),
                    )
                )
        return found

    async def abandoned(self, older_than: timedelta) -> list[GeneratorHandle]:
        """Generators that stopped long ago and were never removed.

        A run ending reaps its own, so this only ever finds the ones whose run
        ended while nothing was watching -- a worker killed mid-flight leaves a
        container the database never recorded, and nothing afterwards is
        looking for it. Found one seventeen hours old on a development
        machine, holding a name that a retry of that ordinal would collide
        with.

        Exited only, and only after long enough that no live run could own it.
        A running generator is never touched: ending one is the reconciler's
        job and guessing at it here would stop a test that was working.
        """
        return await asyncio.to_thread(self._abandoned, older_than)

    def _inspect(self, handle: GeneratorHandle) -> GeneratorState:
        try:
            container = self._client.containers.get(handle.external_ref)
        except NotFound:
            return GeneratorState(ordinal=handle.ordinal, present=False)
        container.reload()
        return GeneratorState(
            ordinal=handle.ordinal,
            present=container.status in ("created", "running", "restarting", "paused"),
            exit_code=container.attrs.get("State", {}).get("ExitCode"),
        )

    async def status(self, handles: list[GeneratorHandle]) -> list[GeneratorState]:
        return [await asyncio.to_thread(self._inspect, handle) for handle in handles]

    def _over_disk(self, run_id: uuid.UUID) -> list[int]:
        found = []
        for row in self._client.api.containers(
            size=True, filters={"label": f"{RUN_LABEL}={run_id}"}
        ):
            labels = row.get("Labels") or {}
            if (row.get("SizeRw") or 0) <= int(labels.get(DISK_LABEL) or sys.maxsize):
                continue
            with contextlib.suppress(NotFound):
                self._client.containers.get(row["Id"]).kill()
            found.append(int(labels[ORDINAL_LABEL]))
        return sorted(found)

    async def over_disk(self, run_id: uuid.UUID) -> list[int]:
        """Docker can hold a container to a size only on some file systems, and there only
        when they were set up for it. So it is asked how much each has written."""
        return await asyncio.to_thread(self._over_disk, run_id)

    def _guard_image(self) -> str:
        """This worker's own, which has what the guard needs and no stranger built."""
        if named := os.environ.get("PLIMSOLL_GUARD_IMAGE"):
            return named
        try:
            return str(self._client.containers.get(socket.gethostname()).attrs["Image"])
        except (DockerException, KeyError) as exc:
            raise LimitsNotApplied(
                "The worker cannot tell which image it runs from. Set PLIMSOLL_GUARD_IMAGE to it."
            ) from exc

    def _guards_of(self, generator: str) -> list[Any]:
        return list(
            self._client.containers.list(all=True, filters={"label": f"{GUARD_LABEL}={generator}"})
        )

    def _guard(self, handle: GeneratorHandle, image: str, asked: str) -> None:
        # One that stands goes on, whoever began it: it knows the addresses that a name has
        # stopped giving, and a new one would close them. One that a try left and that failed
        # is replaced, and the rules it made stay until the new one's.
        guards = self._guards_of(handle.external_ref)
        if any(_stands(guard, asked) for guard in guards):
            return
        for old in guards:
            old.remove(force=True)
        guard = self._client.containers.run(
            image,
            ["python", "-m", "plimsoll_worker.guard"],
            detach=True,
            network_mode=f"container:{handle.external_ref}",
            environment={"PLIMSOLL_GUARD": asked},
            labels={GUARD_LABEL: handle.external_ref},
            # Changing this one network's rules, and nothing else at all.
            user="0",
            cap_drop=["ALL"],
            cap_add=["NET_ADMIN"],
            security_opt=["no-new-privileges"],
            read_only=True,
            tmpfs={"/run": "size=1m"},
            mem_limit="128m",
            pids_limit=32,
            restart_policy=cast("Any", {"Name": "no"}),
            log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "1m"}),
        )
        deadline = time.monotonic() + GUARD_SECONDS
        while time.monotonic() < deadline:
            guard.reload()
            said = guard.logs().decode(errors="replace").strip()
            if READY in said.splitlines():
                return
            if guard.status in ("exited", "dead"):
                raise LimitsNotApplied(
                    "The run's network limits could not be applied: "
                    + (said.splitlines()[-1][:300] if said else "the guard ended without a word.")
                )
            time.sleep(0.2)
        raise LimitsNotApplied("The run's network limits took too long to apply.")

    async def limit_egress(
        self, run_id: uuid.UUID, handles: list[GeneratorHandle], egress: Egress
    ) -> None:
        # Once: the guard goes on looking names up by itself.
        if run_id in self._guarded:
            return
        if not get_settings().generator_network_limits:
            logger.warning(
                "run %s may connect anywhere: PLIMSOLL_GENERATOR_NETWORK_LIMITS is off", run_id
            )
            self._guarded.add(run_id)
            return
        asked = json.dumps(
            {"hosts": egress.hosts, "networks": egress.networks, "control": egress.control}
        )
        try:
            image = await asyncio.to_thread(self._guard_image)
            await asyncio.gather(
                *(asyncio.to_thread(self._guard, handle, image, asked) for handle in handles)
            )
        except DockerException as exc:
            raise LimitsNotApplied(
                f"The run's network limits could not be applied: {str(exc)[:300]}"
            ) from exc
        self._guarded.add(run_id)

    def _remove(self, handle: GeneratorHandle) -> None:
        for guard in self._guards_of(handle.external_ref):
            with contextlib.suppress(DockerException):
                guard.remove(force=True)
        try:
            self._client.containers.get(handle.external_ref).remove(force=True)
        except (NotFound, DockerException):
            # Already gone is the outcome teardown wanted.
            pass

    async def teardown(self, handles: list[GeneratorHandle]) -> None:
        for handle in handles:
            await asyncio.to_thread(self._remove, handle)

    async def limits_of(self, handle: GeneratorHandle) -> dict[str, int]:
        """What the daemon actually applied, rather than what was asked for."""

        def read() -> dict[str, int]:
            config = self._client.containers.get(handle.external_ref).attrs["HostConfig"]
            return {
                "memory": int(config.get("Memory") or 0),
                "nano_cpus": int(config.get("NanoCpus") or 0),
            }

        return await asyncio.to_thread(read)

    async def restart_policy(self, handle: GeneratorHandle) -> str:
        def read() -> str:
            container = self._client.containers.get(handle.external_ref)
            policy = container.attrs["HostConfig"].get("RestartPolicy") or {}
            return str(policy.get("Name", ""))

        return await asyncio.to_thread(read)

    async def check(self, image: str) -> tuple[bool, str]:
        """Can this runtime create a generator right now, with this image?

        Both halves matter and fail differently: an unreachable daemon is an
        operator's problem, a missing image is a build or pull that never
        happened. Saying which one saves the guess.
        """

        def probe() -> tuple[bool, str]:
            try:
                self._client.ping()
            except DockerException as exc:
                return False, f"The container runtime is unreachable: {exc}"
            try:
                self._client.images.get(image)
            except ImageNotFound:
                return False, f"The image {image} is not present on the runtime."
            except DockerException as exc:
                return False, f"The image could not be inspected: {exc}"
            return True, f"The runtime is reachable and {image} is present."

        return await asyncio.to_thread(probe)
