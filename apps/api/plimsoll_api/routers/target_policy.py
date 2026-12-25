from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import target_policy as service
from plimsoll_contracts.policy import TargetPolicyResponse, TargetPolicyUpdate

router = APIRouter(prefix="/api/v1/target-policy", tags=["policy"])


def _response(row: Any) -> TargetPolicyResponse:
    return TargetPolicyResponse(
        version=row.version,
        allowlist=list(row.allowlist),
        allowed_elements=list(row.allowed_elements),
        max_virtual_users=row.max_virtual_users,
        max_duration_seconds=row.max_duration_seconds,
        projects_need_targets=row.projects_need_targets,
        created_at=row.created_at,
    )


@router.get(
    "",
    response_model=TargetPolicyResponse,
    dependencies=[Depends(requires(Permission.PROJECT_READ))],
)
async def get_target_policy(session: TenantSession) -> TargetPolicyResponse:
    row = await service.current_policy(session)
    if row is None:
        # No policy and an empty policy permit exactly the same thing, so the
        # unconfigured case is reported as version 0 rather than as an error.
        return TargetPolicyResponse(version=0, allowlist=[])
    return _response(row)


@router.put(
    "",
    response_model=TargetPolicyResponse,
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)
async def replace_target_policy(
    body: TargetPolicyUpdate, principal: CurrentPrincipal, session: TenantSession
) -> TargetPolicyResponse:
    row = await service.replace(session, principal, body)
    return _response(row)
