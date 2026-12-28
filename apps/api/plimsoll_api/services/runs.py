"""Creating a run, and the snapshot that makes it reproducible."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import performance_tests as tests_repo
from plimsoll_api.repositories import runs as repo
from plimsoll_api.repositories import verdicts
from plimsoll_api.security.roles import Permission, held_by, held_everywhere, held_in_project
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_api.services.preflight import Assessment, PreflightInput
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.performance_tests import SlaRuleSpec, WorkloadSpec
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES, RunStatus

TRIGGER_API = "API"
TRIGGER_SCHEDULE = "SCHEDULE"
# What a check run is held to.
NOTHING_FAILED: dict[str, Any] = SlaRuleSpec.model_validate(
    {
        "name": "Nothing failed",
        "metric": "error_rate",
        "operator": "lte",
        "threshold": 0,
        "unit": "%",
    }
).model_dump(mode="json")


@dataclass(frozen=True)
class Scheduled:
    """Which schedule, and which of its times. There is one run for the two."""

    schedule_id: uuid.UUID
    due: datetime


def build_snapshot(
    inputs: PreflightInput,
    assessment: Assessment,
    *,
    workload: WorkloadSpec,
    allocation: list[int],
    target_policy_version: int,
    sla_rules: list[dict[str, Any]],
    pool: Any,
    baseline: dict[str, Any] | None = None,
    check: bool = False,
) -> dict[str, Any]:
    """Everything the run needs, resolved, so nothing read after it starts
    comes from mutable configuration."""
    return {
        "plans": [
            {
                "scriptRepoId": str(plan.script_repo_id),
                "commitSha": assessment.resolved[index],
                # What was asked for, beside what it meant at that moment.
                "ref": plan.ref,
                "planPath": plan.plan_path,
                "users": plan.virtual_users,
                "variables": assessment.variables.get(index, []),
                "advice": [
                    item.model_dump(mode="json") for item in assessment.advice.get(index, [])
                ],
                "parentTransactions": assessment.parents.get(index, False),
                "sharedOut": [
                    item.model_dump(mode="json") for item in assessment.shared_out.get(index, [])
                ],
            }
            for index, plan in enumerate(inputs.plans)
        ],
        "workload": workload.model_dump(mode="json"),
        "generators": [
            {"ordinal": ordinal, "users": users} for ordinal, users in enumerate(allocation)
        ],
        "slaRules": sla_rules,
        "baseline": baseline,
        "check": check,
        "targetPolicyVersion": target_policy_version,
        "allowlist": inputs.allowlist,
        "allowedElements": inputs.allowed_elements,
        # With the allowlist, where the run's network lets its generators go.
        "targets": assessment.targets,
        # The pool as it was when the run was accepted. Without this the
        # image, the runtime and the sizing were read live at provision time,
        # minutes later: a pool edited in that window changed what executed,
        # past the preflight that had approved something else. Switching a
        # pool's runtime was worse -- teardown would look in the runtime the
        # pool names now, find nothing, and leave the generators running.
        "pool": {
            "id": str(pool.id),
            "runtime": pool.runtime,
            "image": str(dict(pool.config)["image"]),
            "memoryLimit": dict(pool.config).get("memoryLimit"),
            "cpuLimit": dict(pool.config).get("cpuLimit"),
        },
    }


async def create(
    session: AsyncSession,
    principal: AccessClaims,
    test_id: uuid.UUID,
    snapshot: dict[str, Any],
    scheduled: Scheduled | None = None,
) -> Any:
    test = await tests_repo.get(session, test_id)
    if test is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such performance test.")

    run_number = await repo.next_run_number(session, test.project_id)
    row = await repo.insert(
        session,
        org_id=principal.organization_id,
        project_id=test.project_id,
        test_id=test_id,
        run_number=run_number,
        initiated_by=principal.user_id,
        trigger_source=TRIGGER_SCHEDULE if scheduled else TRIGGER_API,
        schedule_id=scheduled.schedule_id if scheduled else None,
        scheduled_for=scheduled.due if scheduled else None,
        snapshot=snapshot,
    )
    await repo.insert_generators(
        session,
        org_id=principal.organization_id,
        run_id=row.id,
        pool_id=uuid.UUID(snapshot["workload"]["generatorPoolId"]),
        allocation=[generator["users"] for generator in snapshot["generators"]],
    )
    if not snapshot["check"]:
        # One user's single pass must not look like a load test that passed.
        for plan in snapshot["plans"][:1]:
            await verdicts.queue(
                session,
                run_id=row.id,
                script_repo_id=uuid.UUID(plan["scriptRepoId"]),
                commit_sha=plan["commitSha"],
            )
    await audit.record(
        session,
        principal=principal,
        action="run.created",
        entity_type="test_run",
        entity_id=row.id,
        metadata={
            "runNumber": run_number,
            "generators": len(snapshot["generators"]),
            "commits": [plan["commitSha"] for plan in snapshot["plans"]],
            **({"check": True} if snapshot["check"] else {}),
            **({"scheduleId": str(scheduled.schedule_id)} if scheduled else {}),
        },
    )
    return row


async def require(session: AsyncSession, run_id: uuid.UUID) -> Any:
    row = await repo.get(session, run_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such run.")
    return row


async def cancel_all(session: AsyncSession, principal: AccessClaims) -> tuple[list[uuid.UUID], int]:
    """Those it ended, and how many go on because they are not this person's to stop."""
    ended = []
    held = held_by(principal)
    for run in await repo.active(session, principal.user_id):
        there = held if held_everywhere(principal) else held_in_project(held, run.access, run.role)
        if Permission.TEST_EXECUTE not in there:
            continue
        row = await request_stop(session, principal, run.id, cancel=True)
        if row.status == RunStatus.CANCELLED:
            ended.append(run.id)
    return ended, await repo.count_active(session)


async def request_stop(
    session: AsyncSession, principal: AccessClaims, run_id: uuid.UUID, *, cancel: bool
) -> Any:
    """Idempotent by construction: a state write and an announcement.

    A run already terminal is left alone and answered 200 -- repeating stop on
    a stopped run must not re-run a side effect (invariant 5).
    """
    run = await require(session, run_id)
    if run.status in TERMINAL_RUN_STATUSES:
        return run

    # Before RUNNING there is no load to wind down, so a stop is a cancel.
    if run.status == RunStatus.STOPPING and not cancel:
        return run
    abandoning = cancel or run.status != RunStatus.RUNNING
    if abandoning:
        moved = await repo.transition(
            session,
            run_id,
            expected=[
                RunStatus.QUEUED,
                RunStatus.ALLOCATING,
                RunStatus.STARTING,
                RunStatus.RUNNING,
                # A wind-down can hang, and then this is the only way out.
                RunStatus.STOPPING,
            ],
            to=RunStatus.CANCELLED,
            ended=True,
        )
    else:
        moved = await repo.transition(
            session, run_id, expected=[RunStatus.RUNNING], to=RunStatus.STOPPING
        )
    if moved is None:
        # Someone got there first. Their transition stands; ours never happened,
        # so nothing below it runs either -- that is what makes repeating safe.
        return await require(session, run_id)

    await audit.record(
        session,
        principal=principal,
        action="run.cancelled" if cancel else "run.stopped",
        entity_type="test_run",
        entity_id=run_id,
        metadata={"from": run.status},
    )
    return moved
