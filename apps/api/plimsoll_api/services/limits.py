"""How much a project may do, and what of its organisation's targets it may reach.

An organisation's word is final: a project can be given less and never more, and that
is worked out when a run starts, so taking a target from the organisation takes it from
every project.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import limits as repo
from plimsoll_api.repositories import target_policy as policy_repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_api.services.target_policy import validate_entries
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.limits import ProjectLimits, ProjectLimitsResponse
from plimsoll_contracts.targets import within


async def _project(session: AsyncSession, project_id: uuid.UUID) -> Any:
    row = await repo.for_project(session, project_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such project.")
    return row


def permitted_targets(policy: Any | None, project: Any) -> list[str]:
    """What both permit, as one list. Everything after this reads only that."""
    if policy is None:
        return []
    if project.target_allowlist is None:
        return [] if policy.projects_need_targets else list(policy.allowlist)
    return within(list(policy.allowlist), list(project.target_allowlist))


async def targets_for(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    return permitted_targets(
        await policy_repo.current(session), await _project(session, project_id)
    )


async def get(session: AsyncSession, project_id: uuid.UUID) -> ProjectLimitsResponse:
    project = await _project(session, project_id)
    return ProjectLimitsResponse(
        targets=project.target_allowlist,
        max_virtual_users=project.max_virtual_users,
        max_duration_seconds=project.max_duration_seconds,
        effective_targets=permitted_targets(await policy_repo.current(session), project),
        virtual_users_in_use=await repo.users_in_use(session, project_id),
    )


async def replace(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID, body: ProjectLimits
) -> ProjectLimitsResponse:
    before = await _project(session, project_id)
    if body.targets is not None:
        validate_entries(body.targets)
        policy = await policy_repo.current(session)
        permitted = list(policy.allowlist) if policy is not None else []
        kept = before.target_allowlist or []
        for entry in body.targets:
            # One that was here before may have lost its permission since. It
            # permits nothing, and must not stop somebody changing the rest.
            if entry not in kept and not within(permitted, [entry]):
                raise PlimsollError(
                    ErrorCode.VALIDATION_FAILED,
                    f"{entry!r} is outside the targets this organisation permits. A project "
                    "can be given some of those and no others.",
                    {"entry": entry},
                )
    await repo.replace(
        session,
        project_id,
        targets=body.targets,
        max_virtual_users=body.max_virtual_users,
        max_duration_seconds=body.max_duration_seconds,
    )
    await audit.record(
        session,
        principal=principal,
        action="project.limits_updated",
        entity_type="project",
        entity_id=project_id,
        metadata={
            "before": {
                "targets": before.target_allowlist,
                "maxVirtualUsers": before.max_virtual_users,
                "maxDurationSeconds": before.max_duration_seconds,
            },
            "after": body.model_dump(mode="json"),
        },
    )
    return await get(session, project_id)


async def problems(
    session: AsyncSession, project_id: uuid.UUID, *, users: int, seconds: int
) -> list[str]:
    """What a run of this size would exceed, each with both figures."""
    policy = await policy_repo.current(session)
    found = []
    for whose, limit, scope in (
        ("this project", await _project(session, project_id), project_id),
        ("the organisation", policy, None),
    ):
        if limit is None:
            continue
        if limit.max_duration_seconds is not None and seconds > limit.max_duration_seconds:
            found.append(
                f"The test lasts {seconds} seconds; {whose} may run one for "
                f"{limit.max_duration_seconds}."
            )
        if limit.max_virtual_users is not None:
            busy = await repo.users_in_use(session, scope)
            if users + busy > limit.max_virtual_users:
                found.append(
                    f"The test asks for {users} virtual users"
                    + (f" and {busy} are running" if busy else "")
                    + f"; {whose} may have {limit.max_virtual_users} at once."
                )
    return found


async def claim(
    session: AsyncSession,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    users: int,
    seconds: int,
) -> None:
    """In the transaction that writes the run, before the pool's lock is taken."""
    await repo.lock(session, org_id)
    if found := await problems(session, project_id, users=users, seconds=seconds):
        raise PlimsollError(ErrorCode.TEST_NOT_RUNNABLE, " ".join(found))
