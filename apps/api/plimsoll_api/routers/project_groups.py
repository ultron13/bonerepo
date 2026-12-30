"""The groups of the identity provider that have a role in a project."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import groups as service
from plimsoll_contracts.groups import GroupRole, ProjectGroupCreate, ProjectGroupUpdate
from plimsoll_contracts.pagination import Page

# Whoever decides who is in a project decides its groups, and nothing past it.
router = APIRouter(
    prefix="/api/v1/projects/{project_id}/groups",
    tags=["projects"],
    dependencies=[Depends(requires(Permission.PROJECT_ADMIN, of="project_id"))],
)


def group_response(row: Any) -> GroupRole:
    return GroupRole(
        id=row.id,
        group=row.group_name,
        name=row.name,
        role=row.role,
        people=row.people,
        created_at=row.created_at,
    )


@router.get("", response_model=Page[GroupRole])
async def list_project_groups(project_id: uuid.UUID, session: TenantSession) -> Page[GroupRole]:
    return Page(items=[group_response(row) for row in await service.list_for(session, project_id)])


@router.post("", response_model=GroupRole, status_code=201)
async def add_project_group(
    project_id: uuid.UUID,
    body: ProjectGroupCreate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> GroupRole:
    """Counts for each person from their next sign-in, or at once if it had a role here
    already, because who is in it is known then."""
    return group_response(await service.add(session, principal, project_id, body))


@router.patch("/{group_role_id}", response_model=GroupRole)
async def change_project_group(
    project_id: uuid.UUID,
    group_role_id: uuid.UUID,
    body: ProjectGroupUpdate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> GroupRole:
    return group_response(await service.change(session, principal, project_id, group_role_id, body))


@router.delete("/{group_role_id}", status_code=204)
async def remove_project_group(
    project_id: uuid.UUID,
    group_role_id: uuid.UUID,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> Response:
    await service.remove(session, principal, project_id, group_role_id)
    return Response(status_code=204)
