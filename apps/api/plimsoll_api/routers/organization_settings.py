"""What an organisation's administrators decide for all of it."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.repositories import organizations as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import audit
from plimsoll_contracts.organizations import OrganizationSettings

router = APIRouter(
    prefix="/api/v1/organization-settings",
    tags=["organizations"],
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)


@router.get("", response_model=OrganizationSettings)
async def get_settings(session: TenantSession) -> OrganizationSettings:
    return OrganizationSettings.model_validate({"newProjects": await repo.new_projects(session)})


@router.put("", response_model=OrganizationSettings)
async def replace_settings(
    body: OrganizationSettings, principal: CurrentPrincipal, session: TenantSession
) -> OrganizationSettings:
    before = await repo.new_projects(session)
    if before != body.new_projects:
        await repo.set_new_projects(session, body.new_projects)
        await audit.record(
            session,
            principal=principal,
            action="organization.settings_updated",
            entity_type="organization",
            entity_id=principal.organization_id,
            metadata={"newProjects": {"before": before, "after": body.new_projects}},
        )
    return body
