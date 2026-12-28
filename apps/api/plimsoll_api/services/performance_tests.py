"""A test is one document: workload, plans, and SLA rules together.

The documented API has no endpoints for plans or rules, and a rule that
outlives the test it constrains is a bug waiting to be found, so they are
replaced atomically under the optimistic-lock guard.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import performance_tests as repo
from plimsoll_api.repositories import pools as pools_repo
from plimsoll_api.repositories import script_repos as script_repos_repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_api.services import projects as projects_service
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.performance_tests import (
    SlaRuleSpec,
    TestCreate,
    TestPlanSpec,
    TestUpdate,
    WorkloadSpec,
)

UPDATABLE = {"name", "description", "configuration", "tags"}


@dataclass(frozen=True)
class TestDocument:
    row: Any
    plans: list[TestPlanSpec]
    sla_rules: list[SlaRuleSpec]


async def _check_references(
    session: AsyncSession,
    project_id: uuid.UUID,
    configuration: WorkloadSpec,
    plans: list[TestPlanSpec],
) -> None:
    """Every unknown reference is collected, so a caller fixes the set rather
    than one identifier per request.

    A repository of another project is one too, although whoever asks may see it: running
    its plan opens that project's Git secret, and shows its results to whoever sees this.
    """
    problems: dict[str, Any] = {}
    if await pools_repo.get(session, configuration.generator_pool_id) is None:
        problems["generatorPoolId"] = str(configuration.generator_pool_id)

    missing = [
        str(plan.script_repo_id)
        for plan in plans
        if (found := await script_repos_repo.get(session, plan.script_repo_id)) is None
        or found.project_id != project_id
    ]
    if missing:
        problems["scriptRepoIds"] = missing

    if problems:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "The test refers to resources that do not exist in its project.",
            problems,
        )


async def _document(session: AsyncSession, row: Any) -> TestDocument:
    plans = [
        TestPlanSpec(
            script_repo_id=plan.script_repo_id,
            pinned_ref=plan.pinned_ref,
            virtual_users=plan.virtual_users,
            execution_order=plan.execution_order,
        )
        for plan in await repo.plans_for(session, row.id)
    ]
    rules = [
        SlaRuleSpec(
            name=rule.name,
            metric=rule.metric,
            entity=rule.entity,
            operator=rule.operator,
            threshold=rule.threshold,
            unit=rule.unit,
            severity=rule.severity,
            enabled=rule.enabled,
        )
        for rule in await repo.sla_rules_for(session, row.id)
    ]
    return TestDocument(row=row, plans=plans, sla_rules=rules)


async def create(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID,
    body: TestCreate,
    *,
    copied_from: uuid.UUID | None = None,
) -> TestDocument:
    await projects_service.require(session, project_id)
    await _check_references(session, project_id, body.configuration, body.plans)

    row = await repo.insert(
        session,
        org_id=principal.organization_id,
        project_id=project_id,
        created_by=principal.user_id,
        name=body.name,
        description=body.description,
        configuration=body.configuration.model_dump(mode="json"),
        tags=body.tags,
    )
    await repo.replace_plans(
        session, org_id=principal.organization_id, test_id=row.id, plans=body.plans
    )
    await repo.replace_sla_rules(
        session, org_id=principal.organization_id, test_id=row.id, rules=body.sla_rules
    )
    await audit.record(
        session,
        principal=principal,
        action="test.created",
        entity_type="performance_test",
        entity_id=row.id,
        metadata={
            "plans": len(body.plans),
            "slaRules": len(body.sla_rules),
            **({"copiedFrom": str(copied_from)} if copied_from else {}),
        },
    )
    return await _document(session, row)


async def copy(
    session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID, name: str
) -> TestDocument:
    """A test of its own, in the same project, with the same load, plan and limits.

    Not its baseline, which is a run of the other one, and not its schedules: two tests
    at the same moment is not what somebody who copies one is asking for.
    """
    source = await require_live(session, test_id)
    # Constructed and not checked again: a rule from before a check was added is
    # still a rule, and is copied as it is.
    body = TestCreate.model_construct(
        name=name,
        description=source.row.description,
        configuration=WorkloadSpec.model_validate(source.row.configuration),
        plans=source.plans,
        sla_rules=source.sla_rules,
        tags=list(source.row.tags),
    )
    return await create(session, principal, source.row.project_id, body, copied_from=test_id)


async def require(session: AsyncSession, test_id: uuid.UUID) -> TestDocument:
    row = await repo.get(session, test_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such performance test.")
    return await _document(session, row)


async def require_live(session: AsyncSession, test_id: uuid.UUID) -> TestDocument:
    """One that may still be run. Deleting keeps the row, for the sake of its runs."""
    document = await require(session, test_id)
    project = await projects_service.require(session, document.row.project_id)
    if document.row.status == "ARCHIVED":
        raise PlimsollError(ErrorCode.NOT_FOUND, "This test was deleted.")
    if project.status == "ARCHIVED":
        raise PlimsollError(ErrorCode.NOT_FOUND, "The project of this test was deleted.")
    return document


async def update(
    session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID, body: TestUpdate
) -> TestDocument:
    current = await require(session, test_id)

    if body.configuration is not None or body.plans is not None:
        await _check_references(
            session,
            current.row.project_id,
            body.configuration or WorkloadSpec.model_validate(current.row.configuration),
            body.plans if body.plans is not None else current.plans,
        )

    changes: dict[str, Any] = {}
    for column, value in body.model_dump(exclude_unset=True, mode="json").items():
        if column in UPDATABLE:
            changes[column] = value
    if "configuration" in changes:
        changes["configuration"] = json.dumps(changes["configuration"])

    row = await repo.update_document(session, test_id, body.version, changes)
    if row is None:
        raise PlimsollError(
            ErrorCode.CONFLICT,
            "This test was modified by someone else; reload it and reapply your change.",
            {"expectedVersion": body.version},
        )

    metadata: dict[str, Any] = {"version": row.version}
    fields = set(changes)
    if body.plans is not None and body.plans != current.plans:
        fields.add("plans")
    if body.sla_rules is not None and body.sla_rules != current.sla_rules:
        # In full, and not just that they changed. A looser limit makes a
        # failing release pass, so who loosened which one has to be answerable.
        fields.add("slaRules")
        metadata["slaRules"] = {
            "before": [rule.model_dump(mode="json") for rule in current.sla_rules],
            "after": [rule.model_dump(mode="json") for rule in body.sla_rules],
        }
    metadata["fields"] = sorted(fields)

    # Absent means leave alone; an empty list means clear.
    if body.plans is not None:
        await repo.replace_plans(
            session, org_id=principal.organization_id, test_id=test_id, plans=body.plans
        )
    if body.sla_rules is not None:
        await repo.replace_sla_rules(
            session, org_id=principal.organization_id, test_id=test_id, rules=body.sla_rules
        )

    await audit.record(
        session,
        principal=principal,
        action="test.updated",
        entity_type="performance_test",
        entity_id=test_id,
        metadata=metadata,
    )
    return await _document(session, row)


async def archive(session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID) -> None:
    await require(session, test_id)
    if await repo.archive(session, test_id):
        await audit.record(
            session,
            principal=principal,
            action="test.deleted",
            entity_type="performance_test",
            entity_id=test_id,
        )
