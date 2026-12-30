"""The groups of the identity provider that have a role in the whole organisation."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.routers.project_groups import group_response
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import groups as service
from plimsoll_contracts.groups import GroupRole, OrganizationGroupCreate, OrganizationGroupUpdate
from plimsoll_contracts.pagination import Page

router = APIRouter(
    prefix="/api/v1/organization-groups",
    tags=["organizations"],
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)


@router.get("", response_model=Page[GroupRole])
async def list_organization_groups(session: TenantSession) -> Page[GroupRole]:
    return Page(items=[group_response(row) for row in await service.list_for(session, None)])


@router.post("", response_model=GroupRole, status_code=201)
async def add_organization_group(
    body: OrganizationGroupCreate, principal: CurrentPrincipal, session: TenantSession
) -> GroupRole:
    return group_response(await service.add(session, principal, None, body))


@router.patch("/{group_role_id}", response_model=GroupRole)
async def change_organization_group(
    group_role_id: uuid.UUID,
    body: OrganizationGroupUpdate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> GroupRole:
    return group_response(await service.change(session, principal, None, group_role_id, body))


@router.delete("/{group_role_id}", status_code=204)
async def remove_organization_group(
    group_role_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    await service.remove(session, principal, None, group_role_id)
    return Response(status_code=204)
