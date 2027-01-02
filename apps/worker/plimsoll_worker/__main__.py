"""The worker process: consume, reconcile, repeat.

It ships in the API's image with a different command. One codebase (ADR-0001),
one build, and a service that scales and fails on its own.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import InterfaceError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.logging import configure_logging
from plimsoll_api.messaging import (
    ERRORS_KIND,
    METRICS_GROUP,
    METRICS_INGESTION,
    POOL_PROBES,
    RUNS_EXECUTION,
    WORKER_GROUP,
    Delivery,
    RedisStreamBus,
    get_bus,
    live_channel,
    probe_channel,
    run_channel,
)
from plimsoll_api.observability import (
    INGESTION_BEHIND,
    INGESTION_UNFINISHED,
    METRIC_MESSAGES_DROPPED,
    METRIC_WINDOWS,
    RUNS_ENDED,
    WORKER_DECISIONS,
    WORKER_FAILURES,
    mark_tick,
)
from plimsoll_api.repositories import metrics as metrics_repo
from plimsoll_api.repositories import pools as pools_repo
from plimsoll_api.repositories import run_errors as errors_repo
from plimsoll_api.repositories import runs as repo
from plimsoll_api.security.tokens import issue_agent_token
from plimsoll_api.services import baselines, capacity, script_repos, timeline
from plimsoll_api.services import results as results_service
from plimsoll_api.services.comparison import Side
from plimsoll_api.services.presence import Presence
from plimsoll_api.services.sla import RuleOutcome, SlaResult, Verdict, evaluate
from plimsoll_api.storage import bundle_key, clear_expired, ensure_bucket, presign_get
from plimsoll_contracts.agent import Command, GeneratorHealth
from plimsoll_contracts.comparison import RunComparison
from plimsoll_contracts.metrics import percentile
from plimsoll_contracts.performance_tests import SlaRuleSpec
from plimsoll_contracts.runs import TERMINAL_GENERATOR_STATUSES, GeneratorStatus, RunStatus
from plimsoll_contracts.targets import reachable
from plimsoll_worker.addresses import place_of
from plimsoll_worker.bundle import BundleRef, StoreAway, stage
from plimsoll_worker.events import (
    RUN_COMPLETED,
    RUN_FAILED,
    RUN_SLA_BREACHED,
    announce_run,
)
from plimsoll_worker.exports import export_due
from plimsoll_worker.maintenance import (
    purge_dead_sessions,
    purge_metrics,
    purge_receipts,
    reap_abandoned_generators,
)
from plimsoll_worker.metrics import MergedWindow, claim_runs, merge_batch, unseen, windows_in, write
from plimsoll_worker.notifications import notify_due
from plimsoll_worker.reconciler import (
    STARTING_LIMIT,
    Decision,
    GeneratorRow,
    RunView,
    decide,
    failure_reason,
    is_silent,
    lost_fraction,
    stuck_for,
)
from plimsoll_worker.runtime.base import (
    Egress,
    GeneratorHandle,
    GeneratorSpec,
    LimitsNotApplied,
    in_bytes,
)
from plimsoll_worker.runtime.docker import DockerRuntime
from plimsoll_worker.runtime.kubernetes import KubernetesRuntime
from plimsoll_worker.safety import (
    ErrorWindow,
    Failing,
    lookback_seconds,
    stop_reason,
    sustained_errors,
)
from plimsoll_worker.schedules import start_due
from plimsoll_worker.serving import serve
from plimsoll_worker.verdicts import tell_due
from plimsoll_worker.webhooks import deliver_due

TICK_SECONDS = 2
# The probe consumer's own block. The API waits five seconds for an answer, so
# this stays well inside that and costs one idle connection between probes.
PROBE_BLOCK_MS = 2000
# Metrics arrive continuously during a run. A batch is merged before it is
# written, so a wider read is fewer round trips and a better merge.
METRICS_BLOCK_MS = 2000
METRICS_BATCH = 500
# Kubernetes sends SIGTERM and then kills, by default thirty seconds later. The
# loops finish the tick they are in and stop; anything longer than this and the
# kill arrives first, which is the case adoption exists to survive.
SHUTDOWN_GRACE_SECONDS = 20
# Hourly. Nothing here is urgent, and a loop that runs often costs a query.
EXPORT_INTERVAL_SECONDS = 5
NOTIFY_INTERVAL_SECONDS = 5
VERDICT_INTERVAL_SECONDS = 5
SCHEDULE_INTERVAL_SECONDS = 5
WEBHOOK_INTERVAL_SECONDS = 1
CHART_INTERVAL_SECONDS = 10
DISK_INTERVAL_SECONDS = 10
MAINTENANCE_INTERVAL_SECONDS = 3600
# Short and flat: the broker is on the same private network, and the useful
# behaviour is to be waiting when it returns rather than to have backed off.
BROKER_RETRY_SECONDS = 5
# Where a scraper and a liveness probe find the worker. It serves nothing else.
SERVE_PORT = int(os.environ.get("PLIMSOLL_WORKER_PORT", "9100"))
# How much longer than the run an agent's credential stays valid. It covers
# provisioning, the ramp, and the wind-down; it is not a licence to outlive the
# run by any margin that matters.
GRACE_SECONDS = 900
RECLAIM_AFTER = timedelta(seconds=60)
LOOK_AT_BACKLOG_SECONDS = 5
# Every sample a generator sends is on the ingestion stream before it reports
# that it has finished, but the metrics loop may not have read it yet. The
# verdict waits until the stream is empty, or for this long on a busy one.
METRICS_SETTLE_SECONDS = 30
ERRORS_SETTLE_SECONDS = 2
# How long after that a run whose measurements have not all arrived is held open,
# while there is still something on the stream that might be them.
MISSING_LIMIT_SECONDS = 300
# Runs reconciled at once. One slow Git host delays its own run and no other.
CONCURRENT_RUNS = 16
# Only the worker holding a run's lease acts on it. It is renewed while the work
# goes on and lapses by itself if the worker dies.
LEASE_SECONDS = 30
# How often to ask the database what is unfinished, rather than trust that
# every run's message arrived.
SWEEP_SECONDS = 60
# Generators of a run that is over, and that could not be removed: how often to try again,
# and when to leave it. They were told to end, and do so by themselves.
REMOVE_AGAIN_SECONDS = 30
REMOVE_FOR = timedelta(hours=1)
# A database that takes this long was away for everybody else as well.
SLOW_TO_ANSWER = 10
# Judging is tried again on the next tick. After this many failures the run is
# closed with a verdict that says so, instead of never closing.
JUDGING_ATTEMPTS = 5
JUDGED_AT_ONCE = 2
NETWORK = os.environ.get("PLIMSOLL_GENERATOR_NETWORK", "plimsoll_default")
INTERNAL_API_URL = os.environ.get("PLIMSOLL_INTERNAL_API_URL", "http://api:8001")

logger = logging.getLogger("plimsoll.worker")

# The statuses a run may still be moved out of. A run that has already ended is
# not walked backwards by a late tick.
LIVE_RUN_STATUSES: list[str] = [
    RunStatus.QUEUED,
    RunStatus.ALLOCATING,
    RunStatus.STARTING,
    RunStatus.RUNNING,
    RunStatus.STOPPING,
]


# A pool declares which one it uses. Both create the same generator image
# from the same spec; only the launcher differs, which is what keeps `make dev`
# honest about production.
RUNTIMES: dict[str, Callable[[], Any]] = {
    "docker": DockerRuntime,
    "kubernetes": KubernetesRuntime,
}


class JudgingGivenUp(Exception):
    """Every attempt so far failed, or ended the worker that made it."""


def _judging_key(run_id: uuid.UUID) -> str:
    return f"plimsoll:run:{run_id}:judged"


class Orchestrator:
    def __init__(self) -> None:
        self._runtimes: dict[str, Any] = {}
        self._bus = get_bus()
        # Its arithmetic is the most that a worker does at once.
        self._judging = asyncio.Semaphore(JUDGED_AT_ONCE)
        self._waiting_since: dict[uuid.UUID, float] = {}
        # When the charts of a run are next looked after.
        self._chart_after: dict[uuid.UUID, float] = {}
        # And its figures.
        self._figures_after: dict[uuid.UUID, float] = {}
        # And the disks of its generators.
        self._disk_after: dict[uuid.UUID, float] = {}
        # When the generators of a run that is over are next asked to go.
        self._remove_after: dict[uuid.UUID, float] = {}
        # Whether the database was away when it was last asked, and since when it is back.
        self._database_away = False
        self._database_back: datetime | None = None
        # The API and the object store, as a generator knows them.
        self._control: list[tuple[str, int]] = []

    def runtime(self, name: str) -> Any:
        """Built once each and kept: a client carries a connection pool, and
        one per run would leak sockets for as long as the worker lives."""
        if name not in RUNTIMES:
            raise RuntimeError(f"No runtime is implemented for {name}.")
        if name not in self._runtimes:
            self._runtimes[name] = RUNTIMES[name]()
        return self._runtimes[name]

    async def _runtime_for(self, run: sa.Row[Any], org_id: uuid.UUID) -> Any:
        """The runtime the run pinned, not the one its pool names now.

        A pool switched from docker to kubernetes mid-run would otherwise
        strand the generators: teardown would look in the new runtime, find
        nothing, and leave the old ones running against somebody's system.
        """
        pinned = (run.configuration_snapshot or {}).get("pool") or {}
        if pinned.get("runtime"):
            return self.runtime(str(pinned["runtime"]))
        # A run created before the pool was pinned. The live pool is the only
        # thing left to ask, which is exactly the weakness being removed.
        async with session_for_org(org_id, EVERYTHING) as session:
            pool = await pools_repo.get(
                session, uuid.UUID(run.configuration_snapshot["workload"]["generatorPoolId"])
            )
        return self.runtime(pool.runtime if pool is not None else "docker")

    async def reconcile(self, run_id: uuid.UUID, org_id: uuid.UUID) -> bool:
        """Returns whether the run is finished with. One tick, one decision."""
        asked = asyncio.get_running_loop().time()
        try:
            async with session_for_org(org_id, EVERYTHING) as session:
                run = await repo.get(session, run_id)
                if run is None:
                    # Its transaction rolled back, or it never committed. Nothing
                    # to do, and nothing to keep.
                    return True
                generators = await repo.generators_for(session, run_id)
        except (SQLAlchemyError, OSError):
            self._database_away = True
            raise
        if self._database_away or asyncio.get_running_loop().time() - asked > SLOW_TO_ANSWER:
            self._database_away, self._database_back = False, datetime.now(UTC)

        if await self._hold_the_disk(run, org_id):
            return False
        workload = run.configuration_snapshot["workload"]
        failing = await self._target_failing(run, org_id)
        stopped_early = bool((run.summary or {}).get("stoppedEarly"))
        view = RunView(
            status=run.status,
            generators=[
                GeneratorRow(
                    ordinal=row.ordinal,
                    status=row.status,
                    assigned_users=row.assigned_users,
                    external_ref=row.external_ref,
                    last_heartbeat=row.last_heartbeat,
                )
                for row in generators
            ],
            now=datetime.now(UTC),
            duration_seconds=int(workload["durationSeconds"]),
            started_at=run.started_at,
            max_capacity_loss_percent=int(workload.get("maxCapacityLossPercent", 10)),
            degraded=bool(run.degraded),
            since=run.status_changed_at,
            target_failing=failing is not None,
            back_since=self._database_back,
        )
        decision = decide(view)
        WORKER_DECISIONS.labels(decision=decision.name).inc()
        logger.info(
            "run %s is %s with %d generators: %s",
            run_id,
            run.status,
            len(view.generators),
            decision.name,
        )

        if decision is Decision.DONE:
            # A run can be ended without the worker's help -- a cancel over
            # HTTP does exactly that. Whoever ends it, the containers are this
            # process's to remove, so the last tick reaps before letting go.
            return await self._clear(run, org_id)
        if decision is Decision.PROVISION:
            await self._provision(run, org_id, view)
        elif decision is Decision.START:
            # Before the word to start, and not after it.
            try:
                await self._limit_egress(run, org_id, generators)
            except LimitsNotApplied as exc:
                return await self._fail(run, org_id, str(exc))
            except Exception:
                # Tried once more when the time is up, and not failed before that: a
                # worker that was away for long finds its run ready, and can start it.
                if not stuck_for(view, STARTING_LIMIT):
                    raise
                logger.exception("the limits of run %s were never put in place", run.id)
                return await self._fail(run, org_id, NO_LIMITS)
            await self._command(run.id, org_id, RunStatus.RUNNING, Command.START)
        elif decision is Decision.MARK_LOST:
            await self._mark_lost(run.id, org_id, view)
        elif decision is Decision.CONTINUE_DEGRADED:
            async with session_for_org(org_id, EVERYTHING) as session:
                await repo.mark_degraded(session, run.id)
        elif decision is Decision.STOP_OVERRUN:
            await self._stop_overrun(run.id, org_id)
        elif decision is Decision.STOP_FAILING and failing is not None:
            await self._stop_failing(run, org_id, failing)
        elif decision is Decision.FAIL and stopped_early:
            # Its load was already being ended, and what it found stands. A
            # generator lost on the way out does not turn "your service is
            # down" into "the test could not run".
            return await self._complete(run, org_id, view)
        elif decision is Decision.FAIL:
            details = [row.detail for row in generators if row.detail]
            return await self._fail(run, org_id, failure_reason(view, details))
        elif decision is Decision.FINISH:
            return await self._complete(run, org_id, view)
        elif decision is Decision.WAIT and run.status == RunStatus.RUNNING:
            # A target that has moved is let through at its new address. A failure
            # here leaves the limits that were there, and is tried again.
            with contextlib.suppress(LimitsNotApplied):
                await self._limit_egress(run, org_id, generators)
        await self._chart(run, org_id)
        return False

    async def _hold_the_disk(self, run: sa.Row[Any], org_id: uuid.UUID) -> bool:
        """Whether a generator was ended for what it wrote. The next tick sees it lost."""
        if run.status not in (RunStatus.RUNNING, RunStatus.STOPPING):
            return False
        now = asyncio.get_running_loop().time()
        if now < self._disk_after.get(run.id, 0):
            return False
        self._disk_after[run.id] = now + DISK_INTERVAL_SECONDS
        try:
            over = await (await self._runtime_for(run, org_id)).over_disk(run.id)
        except Exception:
            # Nothing is known then, and the run is no worse for it.
            logger.exception("the disks of run %s could not be looked at", run.id)
            return False
        lost = 0
        async with session_for_org(org_id, EVERYTHING) as session:
            for ordinal in over:
                lost += await repo.report_from_agent(
                    session, run.id, ordinal, GeneratorStatus.LOST, detail=WROTE_TOO_MUCH
                )
        if lost:
            logger.warning("run %s: %d generator(s) wrote more than they may", run.id, lost)
        return lost > 0

    async def _chart(self, run: sa.Row[Any], org_id: uuid.UUID) -> None:
        """Keep the points of its charts up with it. Never a reason to hold it up."""
        if run.status not in (RunStatus.RUNNING, RunStatus.STOPPING):
            return
        now = asyncio.get_running_loop().time()
        if now < self._chart_after.get(run.id, 0):
            return
        self._chart_after[run.id] = now + CHART_INTERVAL_SECONDS
        try:
            async with session_for_org(org_id, EVERYTHING) as session:
                await timeline.extend(session, run, org_id=org_id, now=datetime.now(UTC))
            if now >= self._figures_after.get(run.id, 0):
                self._figures_after[run.id] = now + results_service.KEEP_UP_SECONDS
                async with session_for_org(org_id, EVERYTHING) as session:
                    await results_service.keep_up(session, run)
        except Exception:
            logger.exception("the charts of run %s are behind", run.id)

    async def _limit_egress(
        self, run: sa.Row[Any], org_id: uuid.UUID, generators: list[sa.Row[Any]]
    ) -> None:
        snapshot = run.configuration_snapshot
        # A run accepted before its targets were kept names them nowhere. What it
        # may reach is then what its organisation permits by name.
        hosts, networks = reachable(snapshot.get("targets") or [], snapshot.get("allowlist") or [])
        if not self._control:
            # Asked of the store and not of a setting: each cloud's is somewhere else.
            store = await asyncio.to_thread(presign_get, bundle_key(run.id), seconds=60)
            self._control = sorted({place_of(address) for address in (INTERNAL_API_URL, store)})
        await (await self._runtime_for(run, org_id)).limit_egress(
            run.id,
            [
                GeneratorHandle(ordinal=row.ordinal, external_ref=row.external_ref)
                for row in generators
                if row.external_ref and row.status not in TERMINAL_GENERATOR_STATUSES
            ],
            Egress(hosts=hosts, networks=networks, control=self._control),
        )

    async def _provision(self, run: sa.Row[Any], org_id: uuid.UUID, view: RunView) -> None:
        async with session_for_org(org_id, EVERYTHING) as session:
            # ALLOCATING as well as QUEUED: re-entering is how a run
            # abandoned part-way through recovers, and the conditional update
            # still refuses a second worker running concurrently.
            moved = await repo.transition(
                session,
                run.id,
                expected=[RunStatus.QUEUED, RunStatus.ALLOCATING],
                to=RunStatus.ALLOCATING,
            )
        if moved is None:
            # Another worker took it, or it has already moved past allocation.
            # Provisioning twice is exactly the failure at-least-once delivery
            # invites, and this is where it is refused.
            return

        # Before anything is created: a previous attempt may have made
        # containers and died before recording them. Adopting them makes the
        # rows describe what exists, which is what lets them be torn down and
        # what stops this attempt colliding with their deterministic names.
        adopted = await self._adopt_orphans(run, org_id, view)

        image, resources = await self._pool_settings(run, org_id)
        ttl = view.duration_seconds + GRACE_SECONDS
        disk = get_settings().generator_disk_limit

        try:
            # Once per run, before any container exists. An unreachable
            # repository must fail the run, not produce generators with
            # nothing to execute.
            bundle = await self._stage(run, org_id)
        except StoreAway:
            await self._fail(run, org_id, NOT_STORED)
            raise
        except Exception:
            await self._fail(run, org_id, "The plan could not be fetched from its repository.")
            raise
        bundle_url = await asyncio.to_thread(presign_get, bundle.key, seconds=ttl)

        specs = [
            GeneratorSpec(
                run_id=run.id,
                ordinal=generator.ordinal,
                image=image,
                network=NETWORK,
                environment={
                    "PLIMSOLL_API_URL": INTERNAL_API_URL,
                    "PLIMSOLL_RUN_ID": str(run.id),
                    "PLIMSOLL_ORDINAL": str(generator.ordinal),
                    "PLIMSOLL_RUN_TOKEN": issue_agent_token(
                        run.id, ordinal=generator.ordinal, org_id=org_id, ttl_seconds=ttl
                    ),
                    # A URL, not a credential: it grants this one object for
                    # this one run's lifetime and nothing else.
                    "PLIMSOLL_BUNDLE_URL": bundle_url,
                    "PLIMSOLL_BUNDLE_SHA256": bundle.sha256,
                    "PLIMSOLL_DISK_LIMIT_BYTES": str(in_bytes(disk)),
                },
                labels={"plimsoll.run": str(run.id)},
                memory_limit=resources.get("memoryLimit"),
                cpu_limit=resources.get("cpuLimit"),
                disk_limit=disk,
            )
            # An ordinal that already carries a container is never given a
            # second one, so a retried provision fills only the gaps.
            for generator in view.generators
            if generator.external_ref is None and generator.ordinal not in adopted
        ]

        try:
            handles = await (await self._runtime_for(run, org_id)).provision(specs)
        except Exception:
            # What is there now was made by a worker that had this run before, and whose
            # call took longer than its hold. It is taken over, and the next tick goes on.
            if await self._made_meanwhile(run, org_id, view) - adopted:
                raise
            # provision is all-or-nothing, so there is nothing to reap here --
            # only a run to fail, loudly rather than by stalling in ALLOCATING.
            await self._fail(run, org_id, "The generators could not be created.")
            raise

        async with session_for_org(org_id, EVERYTHING) as session:
            for handle in handles:
                await repo.attach_external_ref(session, run.id, handle.ordinal, handle.external_ref)
            await repo.transition(
                session, run.id, expected=[RunStatus.ALLOCATING], to=RunStatus.STARTING
            )

    async def _made_meanwhile(self, run: sa.Row[Any], org_id: uuid.UUID, view: RunView) -> set[int]:
        try:
            return await self._adopt_orphans(run, org_id, view)
        except Exception:
            # Nobody can say, and the run ends with the reason that there was.
            logger.exception("could not look at what run %s has", run.id)
            return set()

    async def _adopt_orphans(self, run: sa.Row[Any], org_id: uuid.UUID, view: RunView) -> set[int]:
        """Record containers this run already has that no row describes.

        A worker that died between creating a container and writing its
        reference left one the database never heard of: nothing reaps it, and
        the next attempt collides with its name. Graceful shutdown does not
        help here -- a SIGKILL, an OOM, or a lost node all produce the same
        orphan -- so recovery reads the runtime rather than trusting that the
        last write happened.

        Returns the ordinals that were adopted.
        """
        known = {row.ordinal for row in view.generators if row.external_ref is not None}
        run_id = run.id
        existing = await (await self._runtime_for(run, org_id)).find_by_run(run_id)
        orphans = [handle for handle in existing if handle.ordinal not in known]
        if not orphans:
            return set()

        logger.warning(
            "run %s has %d container(s) no row describes; adopting them",
            run_id,
            len(orphans),
        )
        async with session_for_org(org_id, EVERYTHING) as session:
            for handle in orphans:
                await repo.attach_external_ref(session, run_id, handle.ordinal, handle.external_ref)
        return {handle.ordinal for handle in orphans}

    async def _stage(self, run: sa.Row[Any], org_id: uuid.UUID) -> BundleRef:
        """Git access is assembled inside a transaction; the fetch happens
        outside one -- a clone must never hold a database connection open."""
        async with session_for_org(org_id, EVERYTHING) as session:
            plans = []
            for plan in run.configuration_snapshot["plans"]:
                repo_row = await script_repos.require(session, uuid.UUID(plan["scriptRepoId"]))
                plans.append(
                    {
                        "access": await script_repos.access_for(session, repo_row),
                        "commitSha": plan["commitSha"],
                        "planPath": plan["planPath"],
                    }
                )
        reference = await stage(run.id, plans)
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.record_bundle_digest(session, run.id, reference.sha256)
        return reference

    async def _pool_settings(
        self, run: sa.Row[Any], org_id: uuid.UUID
    ) -> tuple[str, dict[str, Any]]:
        """The image and the resources a generator from this pool gets.

        Sizing belongs to the pool because it belongs with the capacity the
        pool already declares: a pool driving 2000 virtual users per generator
        needs a bigger heap and a bigger container than one driving 200, and
        the two numbers have to move together.
        """
        snapshot = run.configuration_snapshot
        pinned = snapshot.get("pool") or {}
        if pinned.get("image"):
            resources = {
                key: pinned[key]
                for key in ("memoryLimit", "cpuLimit")
                if pinned.get(key) is not None
            }
            return str(pinned["image"]), resources

        # A run created before the pool was pinned. Reading the live pool is
        # what this replaced -- a pool edited after the run was accepted used
        # to change what executed -- so it stays only for runs already queued
        # when this landed.
        async with session_for_org(org_id, EVERYTHING) as session:
            pool = await pools_repo.get(session, uuid.UUID(snapshot["workload"]["generatorPoolId"]))
        if pool is None:
            raise RuntimeError(f"Run {run.id} names a generator pool that no longer exists.")

        config = dict(pool.config)
        resources = {
            key: config[key] for key in ("memoryLimit", "cpuLimit") if config.get(key) is not None
        }
        return str(config["image"]), resources

    async def _command(
        self, run_id: uuid.UUID, org_id: uuid.UUID, status: RunStatus, command: Command
    ) -> None:
        async with session_for_org(org_id, EVERYTHING) as session:
            moved = await repo.transition(
                session,
                run_id,
                expected=[RunStatus.STARTING],
                to=status,
                started=status is RunStatus.RUNNING,
            )
        if moved is None:
            # A stop arrived first. Announcing START now would contradict what
            # the database already says, and the database is the truth.
            return
        # The announcement is a nudge; the agent's next heartbeat carries the
        # same command, so a lost publish costs one interval rather than the run.
        await self._bus.announce(run_channel(run_id), {"command": command.value})

    async def _stop_overrun(self, run_id: uuid.UUID, org_id: uuid.UUID) -> None:
        """Past its duration and still going. Invariant 5 applies to us too: the
        transition is conditional, so asking twice stops it once."""
        async with session_for_org(org_id, EVERYTHING) as session:
            moved = await repo.transition(
                session, run_id, expected=[RunStatus.RUNNING], to=RunStatus.STOPPING
            )
        if moved is not None:
            logger.warning("run %s passed its duration; stopping it", run_id)
            await self._bus.announce(run_channel(run_id), {"command": Command.STOP.value})

    async def _target_failing(self, run: sa.Row[Any], org_id: uuid.UUID) -> Failing | None:
        workload = run.configuration_snapshot["workload"]
        # Absent from a run accepted before there was such a setting, which is
        # then left to do what it was accepted to do.
        percent = workload.get("stopOnErrorsPercent")
        if run.status != RunStatus.RUNNING or percent is None:
            return None
        seconds = int(workload["stopOnErrorsSeconds"])
        async with session_for_org(org_id, EVERYTHING) as session:
            rows = await metrics_repo.recent_errors(
                session, run.id, seconds=lookback_seconds(seconds)
            )
        return sustained_errors(
            [ErrorWindow(time=row.time, count=row.requests, errors=row.errors) for row in rows],
            percent=int(percent),
            seconds=seconds,
        )

    async def _stop_failing(self, run: sa.Row[Any], org_id: uuid.UUID, failing: Failing) -> None:
        """Wind down as a requested stop does, so that what was measured is
        kept. Why is written with the status: the verdict is reached later, and
        perhaps by another worker."""
        workload = run.configuration_snapshot["workload"]
        reason = stop_reason(
            failing,
            percent=int(workload["stopOnErrorsPercent"]),
            seconds=int(workload["stopOnErrorsSeconds"]),
        )
        async with session_for_org(org_id, EVERYTHING) as session:
            moved = await repo.transition(
                session,
                run.id,
                expected=[RunStatus.RUNNING],
                to=RunStatus.STOPPING,
                summary={
                    "reason": reason,
                    "stoppedEarly": {
                        "seconds": failing.seconds,
                        "requests": failing.requests,
                        "errors": failing.errors,
                    },
                },
            )
        if moved is not None:
            logger.warning("run %s: %s", run.id, reason)
            await self._bus.announce(run_channel(run.id), {"command": Command.STOP.value})

    async def _mark_lost(self, run_id: uuid.UUID, org_id: uuid.UUID, view: RunView) -> None:
        async with session_for_org(org_id, EVERYTHING) as session:
            for generator in view.generators:
                if is_silent(generator, view.now, view.back_since):
                    await repo.set_generator_status(
                        session, run_id, generator.ordinal, GeneratorStatus.LOST
                    )

    async def check_image(self, runtime: str, image: str) -> tuple[bool, str]:
        ok, detail = await self.runtime(runtime).check(image)
        return bool(ok), str(detail)

    async def _reap(self, run: sa.Row[Any], org_id: uuid.UUID) -> tuple[int, bool]:
        """Remove every container the run created: how many, and whether they are gone.

        Idempotent, which is what lets it run on every terminal path without
        anyone having to work out whether it already ran: a container that is
        already gone is the outcome this wanted.

        Never a reason not to end the run. Where they ran may be out of reach, or not
        exist here at all, and only a run that has ended tells its generators to stop.
        """
        self._chart_after.pop(run.id, None)
        self._figures_after.pop(run.id, None)
        self._disk_after.pop(run.id, None)
        async with session_for_org(org_id, EVERYTHING) as session:
            rows = await repo.generators_for(session, run.id)
        handles = [
            GeneratorHandle(ordinal=row.ordinal, external_ref=row.external_ref)
            for row in rows
            if row.external_ref
        ]
        try:
            runtime = await self._runtime_for(run, org_id)
            await runtime.teardown(handles)
            # And what a worker had made and died before it was written down.
            known = {handle.external_ref for handle in handles}
            if unknown := [
                handle
                for handle in await runtime.find_by_run(run.id)
                if handle.external_ref not in known
            ]:
                await runtime.teardown(unknown)
        except Exception:
            logger.exception("the generators of run %s could not be removed", run.id)
            return len(handles), False
        return len(handles), True

    async def _clear(self, run: sa.Row[Any], org_id: uuid.UUID) -> bool:
        """Remove what a run that is over left. Returns whether to let go of it."""
        now = asyncio.get_running_loop().time()
        if now < self._remove_after.get(run.id, 0):
            return False
        _, gone = await self._reap(run, org_id)
        if not gone and datetime.now(UTC) - run.status_changed_at < REMOVE_FOR:
            self._remove_after[run.id] = now + REMOVE_AGAIN_SECONDS
            return False
        if not gone:
            logger.error("run %s is over and its generators may still be there", run.id)
        self._remove_after.pop(run.id, None)
        return True

    async def _judge(
        self, run: sa.Row[Any], org_id: uuid.UUID, *, degraded: bool, missing_samples: int
    ) -> tuple[SlaResult, Side, bool, bool]:
        """Judge the run once, against merged data, from the rules it pinned.

        The snapshot's rules rather than the test's: a rule edited after the
        run started describes a different test (invariant 3).
        """
        rules = [
            SlaRuleSpec.model_validate(rule)
            for rule in run.configuration_snapshot.get("slaRules", [])
        ]
        async with session_for_org(org_id, EVERYTHING) as session:
            measured = await results_service.measured(session, run.id)
            generators = await repo.generators_for(session, run.id)
            less_load = await self._less_load(
                session,
                run,
                generators,
                {item.transaction: item.p50 / 1000 for item in measured.results.transactions},
            )
        verdict = evaluate(
            rules,
            measured.results,
            degraded=degraded,
            missing_samples=missing_samples,
            # One user is no load, and an engine that starts is always short.
            doubts=""
            if run.configuration_snapshot.get("check")
            else capacity.doubts(
                [
                    (row.ordinal, GeneratorHealth.model_validate(row.health))
                    for row in generators
                    if row.health is not None
                ]
            ),
            less_load=less_load,
        )
        if unsent := [
            str(row.ordinal)
            for row in generators
            if row.status not in TERMINAL_GENERATOR_STATUSES and row.samples_measured is not None
        ]:
            # Nothing of the verdict, and somebody will look for them.
            said = f"The files of generator {', '.join(unsent)} could not be stored in time."
            verdict = replace(verdict, detail=" ".join(filter(None, [verdict.detail, said])))
        unanswered = any((row.health or {}).get("unanswered") for row in generators)
        return verdict, measured, unanswered, bool(less_load)

    async def _less_load(
        self,
        session: AsyncSession,
        run: sa.Row[Any],
        generators: list[sa.Row[Any]],
        usual: Mapping[str, float],
    ) -> str:
        """How the load fell short of the one that was asked for, or nothing. `usual` is how
        long each request takes for most of its users, in seconds."""
        workload = run.configuration_snapshot["workload"]
        if run.configuration_snapshot.get("check") or (run.summary or {}).get("stoppedEarly"):
            # One request, or a target that was down: each says so itself.
            return ""
        # One that was lost or failed is told apart, as capacity. One that is still there has
        # said how long its load was, and may be sending files that nobody takes.
        generators = [
            row
            for row in generators
            if row.status not in (GeneratorStatus.LOST, GeneratorStatus.FAILED)
        ]
        # Of a rate nobody can say how many are there at once. It has a count of its own.
        there = (
            {}
            if workload.get("arrivals")
            else await results_service.presence_of(session, run, generators, usual)
        )

        def lasted(row: sa.Row[Any]) -> float | None:
            said = (row.health or {}).get("loaded_seconds")
            if said is not None:
                return float(said)
            if run.started_at is None or row.last_heartbeat is None:
                return None
            # One older than that. Its last word comes after its files are away, so it was
            # there no longer than this.
            return float((row.last_heartbeat - run.started_at).total_seconds())

        return capacity.less_than_asked(
            [
                capacity.Load(
                    ordinal=row.ordinal,
                    lasted=lasted(row),
                    users=row.assigned_users,
                    presence=there.get(row.ordinal, Presence()),
                    unfinished=row.status != GeneratorStatus.COMPLETED
                    and row.samples_measured is None,
                )
                for row in generators
            ],
            float(workload["durationSeconds"]),
            stopped=run.status == RunStatus.STOPPING,
        )

    async def _hold_against_baseline(
        self, run: sa.Row[Any], org_id: uuid.UUID, measured: Side
    ) -> tuple[RunComparison | None, dict[str, Any] | None]:
        """Compared with the run that was the baseline when this one started, and the
        limit that makes, if it is to fail anything."""
        pinned = run.configuration_snapshot.get("baseline")
        if not pinned:
            return None, None
        async with session_for_org(org_id, EVERYTHING) as session:
            before = await repo.get(session, uuid.UUID(pinned["runId"]))
        old = baselines.side_of(before) if before is not None else None
        said = None
        if before is not None and old is not None:
            said, _ = await asyncio.to_thread(
                baselines.between, before, old, run, measured, int(pinned["tolerancePercent"])
            )
        if not pinned["gate"]:
            return said, None
        alike = before is not None and baselines.same_load(before, run)
        return said, baselines.as_rule(said, pinned, alike=alike)

    async def _still_missing(self, run: sa.Row[Any], org_id: uuid.UUID) -> int | None:
        """How many measurements never arrived, or None while they still may.

        Each generator says how many it took. What is stored is held against that,
        so a window lost anywhere on the way -- dropped by an agent that was cut off,
        trimmed from a full stream, refused by the database -- is a gap somebody is
        told about and not a better result than the run deserved.
        """

        async def count() -> tuple[int, bool]:
            async with session_for_org(org_id, EVERYTHING) as session:
                told = [row.samples_measured for row in await repo.generators_for(session, run.id)]
                stored = await metrics_repo.samples_stored(session, run.id)
            # None from a generator that was lost, which is already counted as such,
            # or one older than this.
            measured = sum(item for item in told if item is not None)
            return max(measured - stored, 0), None not in told

        missing, certain = await count()
        # The stream is every run's. One that has all of its own need not wait for
        # the others', only for the errors that travel behind the measurements.
        settled = await self._bus.settle(
            METRICS_INGESTION,
            METRICS_GROUP,
            within=ERRORS_SETTLE_SECONDS if certain and not missing else METRICS_SETTLE_SECONDS,
        )
        missing, _ = await count()
        if not missing or settled:
            return missing
        now = asyncio.get_running_loop().time()
        waiting = now - self._waiting_since.setdefault(run.id, now)
        return None if waiting < MISSING_LIMIT_SECONDS else missing

    async def _complete(self, run: sa.Row[Any], org_id: uuid.UUID, view: RunView) -> bool:
        """End the run and say what it meant, together.

        Returns whether it is over: a verdict that could not be reached is
        tried again on the next tick, because everything it needs is stored.
        """
        made, gone = await self._reap(run, org_id)
        missing = await self._still_missing(run, org_id)
        if missing is None:
            return False
        degraded = bool(run.degraded) or lost_fraction(view) > 0
        unanswered = less_load = False
        summary: dict[str, Any] = {
            "generators": made,
            "outcome": str(RunStatus.COMPLETED),
        }
        # Counted before it is tried, and not in this process: one that is killed for its
        # memory while it judges would begin at nought every time and never close the run.
        attempts = await self._bus.count(_judging_key(run.id))
        try:
            if attempts > JUDGING_ATTEMPTS:
                raise JudgingGivenUp
            async with self._judging:
                verdict, measured, unanswered, less_load = await self._judge(
                    run, org_id, degraded=degraded, missing_samples=missing
                )
                comparison, gate = await self._hold_against_baseline(run, org_id, measured)
        except Exception:
            logger.exception("judging run %s failed (attempt %d)", run.id, attempts)
            if attempts < JUDGING_ATTEMPTS:
                return False
            outcome, detail = "FAIL", "The results could not be evaluated."
            summary["sla"] = {"detail": detail, "rules": []}
        else:
            outcome, detail = verdict.outcome.name, verdict.detail
            summary["sla"] = {"detail": detail, "rules": [_rule(item) for item in verdict.rules]}
            summary[results_service.KEPT_RESULTS] = measured.results.model_dump(
                mode="json", by_alias=True
            )
            summary[results_service.KEPT_STRETCHES] = measured.stretches
            if measured.results.steady:
                summary[results_service.KEPT_STEADY_STRETCHES] = measured.steady
            if comparison is not None:
                summary[results_service.KEPT_COMPARISON] = comparison.model_dump(mode="json")
            if gate is not None:
                summary["sla"]["rules"].append(gate)
                if gate["verdict"] != "PASS" and verdict.outcome is not Verdict.INCONCLUSIVE:
                    outcome = "FAIL"

        # One whose generators were the limit is no more to be built on than one that
        # lost some of them, or than one with less load than was asked for.
        degraded = degraded or less_load or outcome == Verdict.INCONCLUSIVE.name
        self._waiting_since.pop(run.id, None)
        if missing:
            summary["missingSamples"] = missing
        if stopped := (run.summary or {}).get("stoppedEarly"):
            # Whatever its limits say, and even with none. Said as a limit that
            # was broken, because that is what it is to whoever made the
            # release, and what every version of the command reports it as.
            outcome = "FAIL"
            detail = " ".join(filter(None, [run.summary["reason"], detail]))
            summary["sla"]["rules"].insert(0, _stopped_rule(run, stopped))
        elif unanswered:
            # Its results are of those who were answered, and look the better for it. How
            # many were not is not known, so no limit can say that it was few enough.
            outcome = "FAIL"
            detail = " ".join(filter(None, [UNANSWERED, detail]))
            summary["unanswered"] = True
            summary["sla"]["rules"].insert(0, UNANSWERED_RULE)

        try:
            # Not after five attempts that ended the worker: this may be what did.
            if attempts <= JUDGING_ATTEMPTS:
                async with self._judging, session_for_org(org_id, EVERYTHING) as session:
                    await timeline.finish(session, run, org_id=org_id)
        except Exception:
            # What was drawn on the way is still there, and the verdict is not in it.
            logger.exception("the charts of run %s could not be finished", run.id)

        async with session_for_org(org_id, EVERYTHING) as session:
            moved = await repo.conclude(
                session,
                run.id,
                expected=LIVE_RUN_STATUSES,
                to=RunStatus.COMPLETED,
                summary=summary,
                sla_result=outcome,
                degraded=degraded or missing > 0,
            )
            if moved is not None:
                await announce_run(session, org_id=org_id, run_id=run.id, event=RUN_COMPLETED)
                if outcome == "FAIL":
                    # A separate event, because a breach is the thing a pipeline
                    # gates on and a completion is not. A run can complete and still
                    # fail its thresholds -- that is the point of having them.
                    await announce_run(
                        session, org_id=org_id, run_id=run.id, event=RUN_SLA_BREACHED
                    )
        if moved is None:
            # Cancelled in the meantime. That ending stands, and has already
            # been announced by whoever decided it.
            return gone
        ended = {
            "PASS": "passed",
            "WARNING": "warning",
            "INCONCLUSIVE": "generators_were_the_limit",
        }.get(outcome, "failed")
        if less_load or (outcome != "INCONCLUSIVE" and (degraded or missing > 0)):
            ended = "incomplete"
        RUNS_ENDED.labels(outcome=ended).inc()
        return gone

    async def _fail(self, run: sa.Row[Any], org_id: uuid.UUID, reason: str) -> bool:
        """End the run and say why. Returns whether nothing of it is left to remove."""
        made, gone = await self._reap(run, org_id)
        if not gone:
            reason = f"{reason} {OUT_OF_REACH}"
        async with session_for_org(org_id, EVERYTHING) as session:
            moved = await repo.conclude(
                session,
                run.id,
                expected=LIVE_RUN_STATUSES,
                to=RunStatus.FAILED,
                summary={
                    "generators": made,
                    "outcome": str(RunStatus.FAILED),
                    "reason": reason,
                },
            )
            if moved is not None:
                await announce_run(session, org_id=org_id, run_id=run.id, event=RUN_FAILED)
        if moved is not None:
            RUNS_ENDED.labels(outcome="could_not_run").inc()
        return gone


NOT_STORED = (
    "The plan was fetched, and could not be stored where the generators get it from. Look at "
    "the file storage of this installation."
)
NO_LIMITS = (
    "The limits on where this run may connect could not be put in place, so it was not started "
    "and sent nothing. The worker's log says what Docker or the cluster answered."
)
OUT_OF_REACH = (
    "The worker could not reach what its generator pool runs on. Check that Docker or the "
    "cluster answers, and that the pool names the one this installation has."
)
WROTE_TOO_MUCH = (
    "A generator wrote more to its disk than it may and was ended. Look for what in the plan "
    "saves files, or ask an operator for a higher PLIMSOLL_GENERATOR_DISK_LIMIT."
)
UNANSWERED = (
    "Users still waited for an answer half a minute after the load was over, and the test was "
    "cut off. What they waited for is in no result. Set a response timeout in the plan: each "
    "is an error then, and the limits decide."
)
UNANSWERED_RULE: dict[str, Any] = {
    "name": "Everybody got an answer",
    "metric": "error_rate",
    "entity": None,
    "operator": "lte",
    "threshold": 0,
    "unit": "%",
    "actual": None,
    "verdict": "FAIL",
    "detail": UNANSWERED,
}


def _stopped_rule(run: sa.Row[Any], stopped: dict[str, int]) -> dict[str, Any]:
    return {
        "name": "The target kept answering",
        "metric": "error_rate",
        "entity": None,
        "operator": "lte",
        "threshold": run.configuration_snapshot["workload"]["stopOnErrorsPercent"],
        "unit": "%",
        "actual": stopped["errors"] / stopped["requests"],
        "verdict": "FAIL",
        "detail": run.summary["reason"],
    }


def _rule(item: RuleOutcome) -> dict[str, Any]:
    return {
        "name": item.name,
        "metric": item.metric,
        "entity": item.entity,
        "operator": item.operator,
        "threshold": item.threshold,
        "unit": item.unit,
        "actual": item.actual,
        "verdict": item.verdict.name,
        "detail": item.detail,
        "wholeRun": item.whole_run,
    }


@dataclass
class _Tracked:
    org_id: uuid.UUID
    # None for a run found by the sweep rather than announced. More than one
    # when the same message was delivered again.
    deliveries: list[Delivery]


class LeaseLost(Exception):
    """Another worker has this run by now, or may have. Whoever has it goes on."""


async def _until_lost(bus: RedisStreamBus, key: str, consumer: str, until: float) -> str:
    """Renew the lease for as long as that works. Returns why it is not ours any more.

    One answer that does not come is no reason to stop asking: the lease is still ours until
    it lapses, and lapsing is what hands the run to a second worker."""
    pause = LEASE_SECONDS / 3
    while True:
        await asyncio.sleep(max(0.0, min(pause, until - time.monotonic())))
        asked = time.monotonic()
        if asked >= until:
            return "it could not be renewed before it lapsed"
        try:
            # Never waits for longer than the lease lasts, whatever the broker does.
            async with asyncio.timeout(until - asked):
                ours = await bus.lease(key, consumer, LEASE_SECONDS)
        except Exception as error:
            WORKER_FAILURES.labels(stage="lease").inc()
            logger.warning("renewing %s failed, and is tried again: %r", key, error)
            pause = LEASE_SECONDS / 15
            continue
        if not ours:
            return "another worker has it"
        # From before the question, because the broker counts from somewhere after that.
        until = asked + LEASE_SECONDS
        pause = LEASE_SECONDS / 3


async def _with_lease(
    bus: RedisStreamBus, run_id: uuid.UUID, consumer: str, work: Callable[[], Awaitable[bool]]
) -> bool:
    """Do the work only if no other worker is doing it, and no longer than that is so. False
    means not finished, which is also the answer when somebody else has it."""
    key = f"plimsoll:run:{run_id}:lease"
    asked = time.monotonic()
    if not await bus.lease(key, consumer, LEASE_SECONDS):
        return False

    holding = asyncio.create_task(_until_lost(bus, key, consumer, asked + LEASE_SECONDS))
    working = asyncio.ensure_future(work())
    try:
        await asyncio.wait({working, holding}, return_when=asyncio.FIRST_COMPLETED)
        if working.done():
            return working.result()
        raise LeaseLost(f"stopped working on run {run_id}: {holding.result()}")
    finally:
        # Stopped, and not only asked to, before anybody else may begin.
        for task in (working, holding):
            task.cancel()
        await asyncio.gather(working, holding, return_exceptions=True)
        try:
            await bus.release(key, consumer)
        except Exception as error:
            # It lapses by itself. What the work came to matters more than this.
            logger.warning("releasing %s failed: %r", key, error)


class _Held:
    """What this worker has in hand.

    It outlives the loop. One that lost its broker begins again, and work that it had begun
    goes on meanwhile: whoever does not know of that begins the same run a second time.
    """

    def __init__(self) -> None:
        # Of this process and of no other, and not the name that it reads the stream by:
        # that one is the machine's, and two on one machine have the same.
        self.holder = f"{socket.gethostname()}-{uuid.uuid4()}"
        self.tracked: dict[uuid.UUID, _Tracked] = {}
        self.working: dict[uuid.UUID, asyncio.Task[None]] = {}
        self.slots = asyncio.Semaphore(CONCURRENT_RUNS)

    async def finish(self, within: float) -> None:
        """A tick is never abandoned half-done if there is time to finish it. Nothing is
        left going afterwards."""
        busy = [task for task in self.working.values() if not task.done()]
        try:
            if busy:
                await asyncio.wait(busy, timeout=within)
        finally:
            for task in busy:
                task.cancel()
            await asyncio.gather(*busy, return_exceptions=True)
        logger.info(
            "reconciler stopped; %d run(s) left unacknowledged for the next worker",
            len(self.tracked),
        )


async def _reconcile(
    bus: RedisStreamBus, orchestrator: Orchestrator, consumer: str, stopping: asyncio.Event
) -> None:
    held = _Held()
    try:
        await _survive_the_broker(
            "reconciler",
            stopping,
            lambda: _reconcile_forever(bus, orchestrator, consumer, stopping, held),
        )
    finally:
        await held.finish(SHUTDOWN_GRACE_SECONDS - 5)


async def _reconcile_forever(
    bus: RedisStreamBus,
    orchestrator: Orchestrator,
    consumer: str,
    stopping: asyncio.Event,
    held: _Held,
) -> None:
    """One run's message is acknowledged only when that run is finished with.

    A worker that dies mid-run leaves it pending, and `reclaim_stale` hands it
    to whoever is alive -- which is the whole reason the decision is computed
    from the database rather than remembered.
    """
    # Here and not once at the start: a broker can come back with nothing in it.
    await bus.ensure_group(RUNS_EXECUTION, WORKER_GROUP)
    tracked, working = held.tracked, held.working
    next_sweep = 0.0

    async def advance(run_id: uuid.UUID, entry: _Tracked) -> None:
        async with held.slots:
            try:
                finished = await _with_lease(
                    bus,
                    run_id,
                    held.holder,
                    lambda: orchestrator.reconcile(run_id, entry.org_id),
                )
            except LeaseLost as lost:
                # Whoever has it goes on from the database, as after a worker that died.
                logger.warning("%s", lost)
                return
            except Exception:
                # One run's failure is not every run's. The message stays
                # unacknowledged, so the next tick tries again from the
                # database rather than from whatever this attempt left behind.
                WORKER_FAILURES.labels(stage="reconcile").inc()
                logger.exception("reconciling run %s failed", run_id)
                return
            if finished:
                for delivery in entry.deliveries:
                    await bus.acknowledge(RUNS_EXECUTION, WORKER_GROUP, delivery)
                tracked.pop(run_id, None)

    while not stopping.is_set():
        deliveries = await bus.read(RUNS_EXECUTION, WORKER_GROUP, consumer, count=10, block_ms=1000)
        deliveries += await bus.reclaim_stale(
            RUNS_EXECUTION, WORKER_GROUP, consumer, idle=RECLAIM_AFTER
        )
        for delivery in deliveries:
            run_id = uuid.UUID(delivery.payload["runId"])
            org_id = uuid.UUID(delivery.payload["organizationId"])
            entry = tracked.setdefault(run_id, _Tracked(org_id, []))
            if all(known.id != delivery.id for known in entry.deliveries):
                entry.deliveries.append(delivery)

        now = asyncio.get_running_loop().time()
        if now >= next_sweep:
            next_sweep = now + SWEEP_SECONDS
            async with session_for_org(None, NOTHING) as session:
                unfinished = await repo.unfinished(session)
            for row in unfinished:
                if row.run_id not in tracked:
                    logger.info("run %s was not on the queue; picking it up", row.run_id)
                    tracked[row.run_id] = _Tracked(row.organization_id, [])

        for run_id, entry in list(tracked.items()):
            current = working.get(run_id)
            if current is None or current.done():
                working[run_id] = asyncio.create_task(advance(run_id, entry))
        for run_id in [key for key, task in working.items() if task.done()]:
            del working[run_id]

        # Recorded after the pass, not before: the number an alert is built
        # on has to mean "work completed", not "work attempted".
        mark_tick()

        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=TICK_SECONDS)


async def _serve_probes(
    bus: RedisStreamBus, orchestrator: Orchestrator, consumer: str, stopping: asyncio.Event
) -> None:
    """Answer pool diagnostics on their own task.

    The API blocks a request on this, so a probe must not wait behind a tick's
    worth of reconciliation. A probe is acknowledged once answered; an
    unanswered one is better retried than lost.
    """
    await bus.ensure_group(POOL_PROBES, WORKER_GROUP)
    while not stopping.is_set():
        deliveries = await bus.read(
            POOL_PROBES, WORKER_GROUP, consumer, count=5, block_ms=PROBE_BLOCK_MS
        )
        for delivery in deliveries:
            runtime = delivery.payload["runtime"]
            try:
                ok, detail = await orchestrator.check_image(runtime, delivery.payload["image"])
            except Exception as exc:
                logger.exception("probing a %s pool failed", runtime)
                ok, detail = False, f"The probe itself failed: {exc}"
            await bus.announce(
                probe_channel(delivery.payload["probeId"]),
                {"ok": "true" if ok else "false", "detail": detail},
            )
            await bus.acknowledge(POOL_PROBES, WORKER_GROUP, delivery)


async def _deliver_webhooks(stopping: asyncio.Event) -> None:
    """Send events onward, on its own task: somebody else's server answers at
    somebody else's pace."""
    working: set[asyncio.Task[None]] = set()
    try:
        while not stopping.is_set():
            await deliver_due(working)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stopping.wait(), timeout=WEBHOOK_INTERVAL_SECONDS)
    finally:
        if working:
            await asyncio.wait(working, timeout=SHUTDOWN_GRACE_SECONDS - 5)


async def _export_results(stopping: asyncio.Event) -> None:
    """Pass results on, on a loop of its own: a receiver that is slow or gone
    delays nothing but itself."""
    while not stopping.is_set():
        await export_due()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=EXPORT_INTERVAL_SECONDS)


async def _notify(stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await notify_due()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=NOTIFY_INTERVAL_SECONDS)


async def _tell_commits(stopping: asyncio.Event) -> None:
    while not stopping.is_set():
        await tell_due()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=VERDICT_INTERVAL_SECONDS)


async def _start_schedules(stopping: asyncio.Event) -> None:
    working: set[asyncio.Task[None]] = set()
    try:
        while not stopping.is_set():
            await start_due(working)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stopping.wait(), timeout=SCHEDULE_INTERVAL_SECONDS)
    finally:
        if working:
            await asyncio.wait(working, timeout=SHUTDOWN_GRACE_SECONDS - 5)


async def _survive_the_broker(
    name: str, stopping: asyncio.Event, body: Callable[[], Awaitable[None]]
) -> None:
    """Run a loop body until asked to stop, and outlive a broker that is not there.

    Every loop in this process reads from Redis, and a connection error was
    escaping all the way out of main -- so a broker restart, a failover, or a
    few seconds of network took the worker down and left it down. That is the
    component that orchestrates every run: while it is gone, nothing starts,
    nothing is reaped, and nothing is judged.

    Kubernetes would restart the pod and Compose would not, but neither is the
    point. A control plane should survive its broker blinking without needing
    to be restarted, because the restart is what turns a blip into a gap.

    Backoff is short and flat rather than exponential: this is a dependency on
    the same private network, and the useful behaviour is to be waiting when it
    comes back rather than to have politely backed off to a minute.
    """
    while not stopping.is_set():
        try:
            await body()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("%s failed; retrying", name)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stopping.wait(), timeout=BROKER_RETRY_SECONDS)


async def _maintain(orchestrator: Orchestrator, stopping: asyncio.Event) -> None:
    """Clear what nothing will read again, on a slow loop of its own.

    Once an hour rather than on a schedule anybody has to install: a
    deployment should not need a cron entry to stop a table growing for ever,
    and an operator who never reads this file should still not find one.

    Failure here is logged and the loop continues. Maintenance falling behind
    is a table that is larger than it should be; maintenance taking the worker
    down is every run stopping.
    """
    while not stopping.is_set():
        try:
            removed = await purge_dead_sessions()
            if removed:
                logger.info("cleared %d finished sign-in session(s)", removed)
            await purge_receipts()
            removed = await asyncio.to_thread(clear_expired)
            if removed:
                logger.info("cleared %d artifact(s) past their retention", removed)
            removed = await purge_metrics()
            if removed:
                logger.info("cleared %d metric window(s) past their retention", removed)
        except Exception:
            logger.exception("clearing expired rows failed")
        # Every runtime, not only the ones already built. Clients are created
        # on demand, so a worker that has just started has none -- and a
        # worker that has just started is exactly when the orphans from the
        # one before it are lying around.
        for name in RUNTIMES:
            try:
                runtime = orchestrator.runtime(name)
            except Exception as exc:
                # A runtime this deployment does not have. Building a Docker
                # client on a Kubernetes-only install fails here, and that is
                # an answer rather than a fault -- said at debug so it is
                # findable without being hourly noise.
                logger.debug("no %s runtime on this deployment: %s", name, exc)
                continue
            try:
                reaped = await reap_abandoned_generators(runtime)
                if reaped:
                    logger.warning(
                        "removed %d abandoned %s generator(s) whose run ended unwatched",
                        reaped,
                        name,
                    )
            except Exception:
                logger.exception("reaping abandoned %s generators failed", name)
        # Interruptible, so a shutdown does not wait out the hour.
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=MAINTENANCE_INTERVAL_SECONDS)


async def _ingest_metrics(bus: RedisStreamBus, consumer: str, stopping: asyncio.Event) -> None:
    """Merge sketches and write them, on its own task.

    Measurement is not execution: a batch that cannot be written is
    acknowledged as lost rather than allowed to stall reconciliation, because a
    run that generated load and lost a window is degraded reporting, not a
    failed test.
    """
    await bus.ensure_group(METRICS_INGESTION, METRICS_GROUP)
    next_reclaim = next_look = 0.0
    while not stopping.is_set():
        if (now := asyncio.get_running_loop().time()) >= next_look:
            next_look = now + LOOK_AT_BACKLOG_SECONDS
            behind, unfinished = await bus.backlog(METRICS_INGESTION, METRICS_GROUP)
            INGESTION_BEHIND.set(behind)
            INGESTION_UNFINISHED.set(unfinished)
        deliveries = await bus.read(
            METRICS_INGESTION,
            METRICS_GROUP,
            consumer,
            count=METRICS_BATCH,
            # Not while there is more to take back.
            block_ms=METRICS_BLOCK_MS if now < next_reclaim else 1,
        )
        now = asyncio.get_running_loop().time()
        if now >= next_reclaim:
            # What a worker that died had read and not written, or this one while the database
            # was away. All of it, a batch at a time: runs wait for it, and not for ever.
            taken = await bus.reclaim_stale(
                METRICS_INGESTION,
                METRICS_GROUP,
                consumer,
                idle=RECLAIM_AFTER,
                count=METRICS_BATCH,
            )
            if len(taken) < METRICS_BATCH:
                next_reclaim = now + RECLAIM_AFTER.total_seconds()
            deliveries += taken
        if deliveries:
            await _write_batch(bus, deliveries)


async def _write_batch(bus: RedisStreamBus, deliveries: list[Delivery]) -> None:
    by_org: dict[uuid.UUID, list[Delivery]] = {}
    for delivery in deliveries:
        try:
            by_org.setdefault(uuid.UUID(delivery.payload["organizationId"]), []).append(delivery)
        except (KeyError, ValueError):
            await bus.acknowledge(METRICS_INGESTION, METRICS_GROUP, delivery)

    for org_id, owned in by_org.items():
        await _write_owned(bus, org_id, owned)


async def _write_owned(bus: RedisStreamBus, org_id: uuid.UUID, owned: list[Delivery]) -> None:
    """Write what one organisation's runs sent, and lose only what cannot be written.

    A batch holds many runs. When it is refused, each half is tried by itself, down
    to the one message that is at fault.
    """
    try:
        async with session_for_org(org_id, EVERYTHING) as session:
            await claim_runs(session, owned)
            fresh = await unseen(session, org_id, owned)
            stored = await write(session, merge_batch(windows_in(fresh)))
            for group in (item for item in fresh if item.get("kind") == ERRORS_KIND):
                await errors_repo.upsert(session, org_id, uuid.UUID(group["runId"]), group)
    except Exception as exc:
        WORKER_FAILURES.labels(stage="metrics").inc()
        if _worth_trying_again(exc):
            # Not the message's fault. Left unacknowledged, it comes back.
            logger.exception("writing metrics failed; the batch will be retried")
            return
        if len(owned) > 1:
            half = len(owned) // 2
            await _write_owned(bus, org_id, owned[:half])
            await _write_owned(bus, org_id, owned[half:])
            return
        # Counted here, and missed by the run it belonged to when that is judged.
        METRIC_MESSAGES_DROPPED.inc()
        logger.exception("a metric message for run %s was dropped", owned[0].payload.get("runId"))
    else:
        METRIC_WINDOWS.inc(len(stored))
        for row in stored:
            await _announce_window(bus, row)
    for delivery in owned:
        await bus.acknowledge(METRICS_INGESTION, METRICS_GROUP, delivery)


def _worth_trying_again(exc: Exception) -> bool:
    """The database is away, busy, or backed out of a deadlock. SQLAlchemy has a class
    for the first and only PostgreSQL's own code for the rest."""
    if isinstance(exc, (OperationalError, InterfaceError, OSError)):
        return True
    state = str(getattr(getattr(exc, "orig", None), "sqlstate", None) or "")
    # Connection, transaction rollback, resources, operator intervention, lock wait.
    return state[:2] in {"08", "40", "53", "57"} or state == "55P03"


async def _announce_window(bus: RedisStreamBus, row: MergedWindow) -> None:
    """After the write, so a subscriber never sees a window the database does
    not yet have. The derived values come off this window's own merged sketch --
    a percentile is computed here, never carried here."""
    await bus.announce(
        live_channel(row.run_id),
        {
            "type": "metric",
            "runId": str(row.run_id),
            "transaction": row.transaction,
            "windowStart": row.window_start,
            "count": str(row.count),
            "errorCount": str(row.error_count),
            "p50": str(percentile(row.sketch, 50)),
            "p95": str(percentile(row.sketch, 95)),
            "p99": str(percentile(row.sketch, 99)),
            "controller": "1" if row.controller else "",
        },
    )


def _stop(stopping: asyncio.Event, received: signal.Signals) -> Callable[[], None]:
    def handler() -> None:
        if stopping.is_set():
            return
        logger.info("%s received; finishing the current tick", received.name)
        stopping.set()

    return handler


async def _drain(work: asyncio.Future[Any], stopping: asyncio.Event) -> None:
    """Give the loops the grace period, then stop waiting.

    Waiting forever would turn a graceful stop into a hang, and the kill that
    follows is exactly the abrupt end this is trying to avoid.
    """
    stopping.set()
    try:
        await asyncio.wait_for(asyncio.shield(work), timeout=SHUTDOWN_GRACE_SECONDS)
    except TimeoutError:
        logger.warning("loops did not stop within %ds; exiting anyway", SHUTDOWN_GRACE_SECONDS)
    except asyncio.CancelledError:
        pass
    finally:
        work.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await work


async def main() -> None:
    configure_logging(get_settings().log_level)
    # Here rather than in a migration or a setup script, so `make dev` needs no
    # extra step and a deployment needs no manual one.
    ensure_bucket()
    bus = get_bus()
    orchestrator = Orchestrator()
    consumer = f"worker-{socket.gethostname()}"
    # SIGTERM is how an orchestrator asks a process to stop, and how a
    # `docker stop` begins. Setting an event rather than raising lets each loop
    # finish the tick it is in: an abandoned reconciliation is the case that
    # leaves containers nothing has recorded.
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for received in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(received, _stop(stopping, received))

    # Six loops, one process: a long reconciliation must never delay a probe,
    # a probe must never delay a run, a burst of metrics must delay neither,
    # and somebody else's server taking ten seconds to answer must delay nothing
    # at all.
    # Each loop is wrapped so that losing the broker is a pause rather than an
    # exit. Without this a connection error escaped to main and the worker
    # stopped -- verified by stopping Redis, which killed it and left it dead
    # after Redis came back.
    work = asyncio.gather(
        _reconcile(bus, orchestrator, consumer, stopping),
        _survive_the_broker("maintenance", stopping, lambda: _maintain(orchestrator, stopping)),
        _survive_the_broker(
            "probes", stopping, lambda: _serve_probes(bus, orchestrator, consumer, stopping)
        ),
        _survive_the_broker("metrics", stopping, lambda: _ingest_metrics(bus, consumer, stopping)),
        _survive_the_broker("webhooks", stopping, lambda: _deliver_webhooks(stopping)),
        _survive_the_broker("exports", stopping, lambda: _export_results(stopping)),
        _survive_the_broker("notifications", stopping, lambda: _notify(stopping)),
        _survive_the_broker("verdicts", stopping, lambda: _tell_commits(stopping)),
        _survive_the_broker("schedules", stopping, lambda: _start_schedules(stopping)),
        serve(SERVE_PORT, stopping),
    )
    try:
        await asyncio.wait_for(work, timeout=None if not stopping.is_set() else 0)
    finally:
        await _drain(work, stopping)


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
