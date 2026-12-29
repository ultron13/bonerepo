from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.pagination import page_of, position_from
from plimsoll_api.repositories import credentials as repo
from plimsoll_api.security.permissions import ANY_PROJECT, Permission, requires
from plimsoll_api.security.roles import GUEST
from plimsoll_api.services import credentials as service
from plimsoll_api.services import projects
from plimsoll_contracts.credentials import CredentialCreate, CredentialResponse
from plimsoll_contracts.host_keys import fingerprint
from plimsoll_contracts.pagination import DEFAULT_PAGE_LIMIT, MAX_PAGE_LIMIT, Page

router = APIRouter(prefix="/api/v1/credentials", tags=["credentials"])


def _response(row: Any) -> CredentialResponse:
    return CredentialResponse(
        id=row.id,
        name=row.name,
        kind=row.kind,
        project_id=row.project_id,
        host_keys=[fingerprint(key) for key in row.host_keys] if row.host_keys else None,
        created_at=row.created_at,
    )


@router.post(
    "",
    response_model=CredentialResponse,
    status_code=201,
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)
async def create_credential(
    body: CredentialCreate, principal: CurrentPrincipal, session: TenantSession
) -> CredentialResponse:
    return _response(await service.create(session, principal, body))


@router.get(
    "",
    response_model=Page[CredentialResponse],
    dependencies=[Depends(requires(Permission.SCRIPT_READ, of=ANY_PROJECT))],
)
async def list_credentials(
    principal: CurrentPrincipal,
    session: TenantSession,
    limit: int = Query(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT),
    cursor: str | None = None,
    project_id: Annotated[uuid.UUID | None, Query(alias="projectId")] = None,
) -> Page[CredentialResponse]:
    """Those of projects that the caller can see, and the shared ones. With `projectId`,
    the ones that this project can use. A guest is not told what the shared ones are
    called: that is about other projects."""
    if project_id is not None:
        await projects.require(session, project_id)
    rows = await repo.list_page(
        session,
        limit=limit + 1,
        after=position_from(cursor),
        usable_in=project_id,
        shared=principal.role != GUEST,
    )
    return page_of(rows, limit, _response)


@router.delete(
    "/{credential_id}/host-keys",
    status_code=204,
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)
async def forget_host_keys(
    credential_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    """For a Git host that has new SSH keys. The next time it is reached, what it shows is
    remembered in place of these."""
    await service.forget_host_keys(session, principal, credential_id)
    return Response(status_code=204)


# There is deliberately no GET /credentials/{id}: a per-credential read is
# where a "reveal" parameter would eventually be added.
@router.delete(
    "/{credential_id}", status_code=204, dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))]
)
async def delete_credential(
    credential_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    await service.delete(session, principal, credential_id)
    return Response(status_code=204)
