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


async def _now(session: TenantSession) -> dict[str, str | int]:
    return {
        "newProjects": await repo.new_projects(session),
        "signInRole": await repo.sign_in_role(session),
        "signInHours": await repo.sign_in_hours(session),
    }


@router.get("", response_model=OrganizationSettings)
async def get_settings(session: TenantSession) -> OrganizationSettings:
    return OrganizationSettings.model_validate(await _now(session))


@router.put("", response_model=OrganizationSettings)
async def replace_settings(
    body: OrganizationSettings, principal: CurrentPrincipal, session: TenantSession
) -> OrganizationSettings:
    before = await _now(session)
    if before["newProjects"] != body.new_projects:
        await repo.set_new_projects(session, body.new_projects)
    if body.sign_in_role is not None and before["signInRole"] != body.sign_in_role:
        await repo.set_sign_in_role(session, body.sign_in_role)
    if body.sign_in_hours is not None and before["signInHours"] != body.sign_in_hours:
        await repo.set_sign_in_hours(session, body.sign_in_hours)
    after = await _now(session)
    if after != before:
        await audit.record(
            session,
            principal=principal,
            action="organization.settings_updated",
            entity_type="organization",
            entity_id=principal.organization_id,
            metadata={
                name: {"before": before[name], "after": after[name]}
                for name in after
                if after[name] != before[name]
            },
        )
    return OrganizationSettings.model_validate(after)
