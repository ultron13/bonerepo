"""Who is in a project, and whether anybody else can see it."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.repositories import members as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import members as service
from plimsoll_api.services import projects
from plimsoll_contracts.pagination import Page
from plimsoll_contracts.projects import (
    AccessChange,
    AccessInput,
    Member,
    MemberCreate,
    MemberUpdate,
)

# The list too: it names people, and says what each of them can do.
router = APIRouter(
    prefix="/api/v1/projects/{project_id}",
    tags=["projects"],
    dependencies=[Depends(requires(Permission.PROJECT_ADMIN, of="project_id"))],
)


def _response(row: Any) -> Member:
    return Member(
        user_id=row.user_id,
        name=row.name,
        email=row.email,
        role=row.role,
        given_role=row.given_role,
        groups=row.group_names,
        status=row.status,
        created_at=row.created_at,
    )


@router.get("/members", response_model=Page[Member])
async def list_members(project_id: uuid.UUID, session: TenantSession) -> Page[Member]:
    await projects.require(session, project_id)
    return Page(items=[_response(row) for row in await repo.list_for(session, project_id)])


@router.post("/members", response_model=Member, status_code=201)
async def add_member(
    project_id: uuid.UUID, body: MemberCreate, principal: CurrentPrincipal, session: TenantSession
) -> Member:
    """By their address: the list of everybody is for the organisation's administrators."""
    return _response(await service.add(session, principal, project_id, str(body.email), body.role))


@router.patch("/members/{user_id}", response_model=Member)
async def change_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    body: MemberUpdate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> Member:
    return _response(await service.change(session, principal, project_id, user_id, body.role))


@router.delete("/members/{user_id}", status_code=204)
async def remove_member(
    project_id: uuid.UUID, user_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    await service.remove(session, principal, project_id, user_id)
    return Response(status_code=204)


@router.get("/access", response_model=AccessChange)
async def get_access(
    project_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> AccessChange:
    """Whether it is open, and what closing it would do."""
    return await service.closing(session, principal, project_id)


@router.put("/access", response_model=AccessChange)
async def set_access(
    project_id: uuid.UUID, body: AccessInput, principal: CurrentPrincipal, session: TenantSession
) -> AccessChange:
    await service.set_access(session, principal, project_id, body.access)
    return await service.closing(session, principal, project_id)
