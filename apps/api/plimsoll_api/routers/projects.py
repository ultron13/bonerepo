from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.pagination import page_of, position_from
from plimsoll_api.repositories import projects as repo
from plimsoll_api.security.permissions import WHAT_THEY_SEE, Permission, requires
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import limits
from plimsoll_api.services import projects as service
from plimsoll_contracts.limits import ProjectLimits, ProjectLimitsResponse
from plimsoll_contracts.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, Page
from plimsoll_contracts.projects import ProjectCreate, ProjectResponse, ProjectUpdate


async def _one(session: AsyncSession, principal: AccessClaims, row: Any) -> ProjectResponse:
    return _response(row, (await service.permissions(session, principal, [row]))[row.id])


router = APIRouter(prefix="/api/v1/projects", tags=["projects"])


def _response(row: Any, held: Iterable[Permission]) -> ProjectResponse:
    return ProjectResponse(
        id=row.id,
        name=row.name,
        project_key=row.project_key,
        description=row.description,
        environment=row.environment,
        status=row.status,
        access=row.access,
        permissions=sorted(held),
        tags=list(row.tags),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.post(
    "",
    response_model=ProjectResponse,
    status_code=201,
    dependencies=[Depends(requires(Permission.PROJECT_WRITE))],
)
async def create_project(
    body: ProjectCreate, principal: CurrentPrincipal, session: TenantSession
) -> ProjectResponse:
    return await _one(session, principal, await service.create(session, principal, body))


@router.get(
    "",
    response_model=Page[ProjectResponse],
    dependencies=[Depends(requires(Permission.PROJECT_READ, of=WHAT_THEY_SEE))],
)
async def list_projects(
    principal: CurrentPrincipal,
    session: TenantSession,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = None,
) -> Page[ProjectResponse]:
    rows = await repo.list_page(session, limit=limit + 1, after=position_from(cursor))
    held = await service.permissions(session, principal, rows)
    return page_of(rows, limit, lambda row: _response(row, held[row.id]))


@router.get(
    "/{project_id}",
    response_model=ProjectResponse,
    dependencies=[Depends(requires(Permission.PROJECT_READ, of="project_id"))],
)
async def get_project(
    project_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> ProjectResponse:
    return await _one(session, principal, await service.require(session, project_id))


@router.patch(
    "/{project_id}",
    response_model=ProjectResponse,
    dependencies=[Depends(requires(Permission.PROJECT_WRITE, of="project_id"))],
)
async def update_project(
    project_id: uuid.UUID,
    body: ProjectUpdate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> ProjectResponse:
    row = await service.update(session, principal, project_id, body)
    return await _one(session, principal, row)


@router.get(
    "/{project_id}/limits",
    response_model=ProjectLimitsResponse,
    dependencies=[Depends(requires(Permission.PROJECT_READ, of="project_id"))],
)
async def get_limits(project_id: uuid.UUID, session: TenantSession) -> ProjectLimitsResponse:
    return await limits.get(session, project_id)


@router.put(
    "/{project_id}/limits",
    response_model=ProjectLimitsResponse,
    # Not PROJECT_WRITE: whoever is limited must not be who lifts it.
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)
async def replace_limits(
    project_id: uuid.UUID,
    body: ProjectLimits,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> ProjectLimitsResponse:
    return await limits.replace(session, principal, project_id, body)


@router.delete(
    "/{project_id}",
    status_code=204,
    dependencies=[Depends(requires(Permission.PROJECT_WRITE, of="project_id"))],
)
async def delete_project(
    project_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    await service.archive(session, principal, project_id)
    return Response(status_code=204)
