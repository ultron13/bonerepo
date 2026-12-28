"""Starting a run, whoever asks: a person, a pipeline, or a schedule.

No session is held while it talks to Git, so this is three short transactions rather
than one long one.
"""

from __future__ import annotations

import uuid
from typing import Any

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.messaging import RUNS_EXECUTION, get_bus
from plimsoll_api.observability import REFUSED
from plimsoll_api.repositories import runs as repo
from plimsoll_api.security.reach import session_for
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import (
    baselines,
    limits,
    performance_tests,
    pools,
    preflight,
    security_events,
    target_policy,
)
from plimsoll_api.services import runs as service
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.performance_tests import WorkloadSpec


async def start(
    test_id: uuid.UUID,
    principal: AccessClaims,
    ref: str | None = None,
    *,
    check: bool = False,
    scheduled: service.Scheduled | None = None,
) -> Any:
    async with session_for(principal) as session:
        inputs = await preflight.gather(session, test_id, ref, check=check)
        document = await performance_tests.require(session, test_id)
        workload = WorkloadSpec.model_validate(document.row.configuration)
        pool = await pools.require(session, workload.generator_pool_id)
        policy = await target_policy.current_policy(session)
        sla_rules = [rule.model_dump(mode="json") for rule in document.sla_rules]
        baseline = await baselines.current(session, test_id)
    if check:
        # The test's limits are about load, and there is none.
        workload, sla_rules, baseline = workload.for_a_check(), [service.NOTHING_FAILED], None

    assessment = await preflight.assess(inputs)
    if not assessment.report.ok:
        outside = [
            check.detail
            for check in assessment.report.checks
            if check.code == "TARGET_ALLOWED" and check.status == "FAIL"
        ]
        if outside:
            REFUSED.labels(reason="target").inc()
            await security_events.caller_refused(
                principal,
                "run.target_refused",
                entity_type="performance_test",
                entity_id=test_id,
                metadata={"reason": outside[0][:1000]},
            )
        raise PlimsollError(
            ErrorCode.TEST_NOT_RUNNABLE,
            "This test cannot run yet.",
            {"checks": [check.model_dump(mode="json") for check in assessment.report.checks]},
        )

    async with session_for(principal) as session:
        # Asked again, alone: another run may have started while Git was read.
        await limits.claim(
            session,
            principal.organization_id,
            document.row.project_id,
            users=workload.virtual_users,
            seconds=workload.duration_seconds,
        )
        allocation = await pools.claim(session, workload.generator_pool_id, workload.virtual_users)
        snapshot = service.build_snapshot(
            inputs,
            assessment,
            workload=workload,
            allocation=allocation,
            target_policy_version=policy.version if policy is not None else 0,
            sla_rules=sla_rules,
            pool=pool,
            baseline=baseline.model_dump(mode="json") if baseline else None,
            check=check,
        )
        row = await service.create(session, principal, test_id, snapshot, scheduled)

    # After the commit: a transaction is never held open across a network call.
    try:
        await get_bus().publish(
            RUNS_EXECUTION,
            {"runId": str(row.id), "organizationId": str(principal.organization_id)},
        )
    # Any broker failure is the same failure: the run is not going to be picked up.
    except Exception as exc:
        # Whoever asked may have lost sight of it since, and the run must not wait for ever.
        async with session_for_org(principal.organization_id, EVERYTHING) as session:
            await repo.transition(session, row.id, expected=["QUEUED"], to="FAILED", ended=True)
            await repo.set_summary(session, row.id, {"error": "The run could not be queued."})
        raise PlimsollError(
            ErrorCode.INTERNAL, "The run could not be queued; nothing was started."
        ) from exc

    return row
