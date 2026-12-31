"""Giving a role to a group, in a project or in the organisation, and taking it away."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import groups as repo
from plimsoll_api.repositories import identity_providers, users_admin
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit, projects
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.groups import (
    OrganizationGroupCreate,
    OrganizationGroupUpdate,
    ProjectGroupCreate,
    ProjectGroupUpdate,
)


async def keep_an_administrator(session: AsyncSession, principal: AccessClaims) -> None:
    """After whatever may have taken administration from the last who had it. Whoever did
    it keeps it, by hand: somebody has to be able to put it right."""
    if await users_admin.count_active_admins(session) > 0:
        return
    if principal.user_id is None:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "Nobody would be left to administer this organisation. Make somebody an "
            "administrator under People first.",
        )
    await users_admin.set_role(session, principal.user_id, "ORG_ADMIN")
    await audit.record(
        session,
        principal=principal,
        action="user.role_changed",
        entity_type="user",
        entity_id=principal.user_id,
        metadata={"orgRole": "ORG_ADMIN", "reason": "the last administrator"},
    )


async def _require(
    session: AsyncSession, project_id: uuid.UUID | None, group_role_id: uuid.UUID
) -> sa.Row[Any]:
    row = await repo.get(session, project_id, group_role_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such group here.")
    return row


async def _changed(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID | None,
    what: str,
    group: str,
    **metadata: Any,
) -> None:
    if project_id is None:
        await identity_providers.name_admin_group(session)
        await keep_an_administrator(session, principal)
    await audit.record(
        session,
        principal=principal,
        action=f"{'organization' if project_id is None else 'project'}.group_{what}",
        entity_type="organization" if project_id is None else "project",
        entity_id=project_id or principal.organization_id,
        metadata={"group": group, **metadata},
    )


async def list_for(session: AsyncSession, project_id: uuid.UUID | None) -> list[sa.Row[Any]]:
    # The table knows only its organisation. Whoever names a project that they cannot see
    # would find its groups.
    if project_id is not None:
        await projects.require(session, project_id)
    return await repo.list_for(session, project_id)


async def add(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID | None,
    body: ProjectGroupCreate | OrganizationGroupCreate,
) -> sa.Row[Any]:
    if project_id is not None:
        await projects.require(session, project_id)
    row = await repo.add(
        session,
        org_id=principal.organization_id,
        project_id=project_id,
        group=body.group,
        name=body.name,
        role=body.role,
    )
    if row is None:
        raise PlimsollError(ErrorCode.CONFLICT, "This group has a role here already.")
    await _changed(session, principal, project_id, "added", body.group, role=body.role)
    return row


async def change(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID | None,
    group_role_id: uuid.UUID,
    body: ProjectGroupUpdate | OrganizationGroupUpdate,
) -> sa.Row[Any]:
    if project_id is not None:
        await projects.require(session, project_id)
    else:
        await users_admin.one_at_a_time(session)
    before = await _require(session, project_id, group_role_id)
    name = body.name if "name" in body.model_fields_set else before.name
    role = body.role or before.role
    if (name, role) == (before.name, before.role):
        return before
    await repo.change(session, group_role_id, name=name, role=role)
    await _changed(
        session,
        principal,
        project_id,
        "changed",
        before.group_name,
        before=before.role,
        after=role,
    )
    return await _require(session, project_id, group_role_id)


async def remove(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID | None,
    group_role_id: uuid.UUID,
) -> None:
    if project_id is not None:
        await projects.require(session, project_id)
    else:
        await users_admin.one_at_a_time(session)
    before = await _require(session, project_id, group_role_id)
    await repo.remove(session, group_role_id)
    await _changed(session, principal, project_id, "removed", before.group_name, role=before.role)
