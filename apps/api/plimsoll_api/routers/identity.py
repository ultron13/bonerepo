"""Configuring an organisation's identity provider."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import groups, users_admin
from plimsoll_api.repositories import identity_providers as repo
from plimsoll_api.security import oidc
from plimsoll_api.security.oidc import OidcError
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.services import audit
from plimsoll_api.services.groups import keep_an_administrator
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.identity import IdentityProvider, IdentityProviderInput, TurningOff

# Configuring who may sign in is the most consequential setting here, so it
# takes the highest permission and is written to the audit trail either way.
router = APIRouter(
    prefix="/api/v1/identity-provider",
    tags=["identity"],
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)


async def _slug_for(org_id: Any) -> str:
    async with session_for_org(org_id, EVERYTHING) as session:
        import sqlalchemy as sa

        return str(
            (await session.execute(sa.text("SELECT slug FROM organizations LIMIT 1"))).scalar_one()
        )


def _response(row: Any, slug: str) -> IdentityProvider:
    return IdentityProvider(
        id=str(row.id),
        issuer=row.issuer,
        client_id=row.client_id,
        groups_claim=row.groups_claim,
        admin_group=row.admin_group,
        allowed_domains=list(row.allowed_domains),
        enabled=row.enabled,
        created_at=row.created_at,
        start_url=f"{get_settings().public_api_url.rstrip('/')}/api/v1/auth/oidc/{slug}/start",
    )


@router.put("", response_model=IdentityProvider)
async def configure(
    body: IdentityProviderInput, principal: CurrentPrincipal, session: TenantSession
) -> IdentityProvider:
    """Reachability is proven before the configuration is stored.

    A provider saved without checking is one whose first failure happens to
    somebody trying to sign in, with nothing to tell them why. Discovery is
    also what confirms the issuer speaks for itself.
    """
    settings = get_settings()
    if body.issuer.startswith("http://") and not settings.oidc_allow_insecure_issuer:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "The issuer must be an https:// URL. Anything on the path to a plain-HTTP "
            "provider can rewrite its discovery document, and with it the keys every "
            "identity token is checked against.",
        )

    try:
        await oidc.prove(body.issuer)
    except OidcError as exc:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc

    await users_admin.one_at_a_time(session)
    ciphertext, key_ref = get_key_provider().encrypt(body.client_secret.encode())
    before = await repo.get_for_org(session)
    admin_group = body.admin_group or None
    await repo.upsert(
        session,
        org_id=principal.organization_id,
        issuer=body.issuer,
        client_id=body.client_id,
        ciphertext=ciphertext,
        key_ref=key_ref,
        groups_claim=body.groups_claim,
        admin_group=admin_group,
        allowed_domains=body.allowed_domains,
        created_by=principal.user_id,
    )
    await groups.set_admin_group(
        session, principal.organization_id, before.admin_group if before else None, admin_group
    )
    await repo.name_admin_group(session)
    # The roles stay, and count again for each person when they sign in with this one.
    same_names = before is None or before.groups_claim == body.groups_claim
    await groups.forget_who(session, unless_from=body.issuer if same_names else None)
    await keep_an_administrator(session, principal)
    row = await repo.get_for_org(session)
    assert row is not None  # Written a moment ago, in this transaction.
    await audit.record(
        session,
        principal=principal,
        action="identity_provider.configured",
        entity_type="identity_provider",
        entity_id=row.id,
        # The issuer and the client id, never the secret.
        metadata={"issuer": body.issuer, "clientId": body.client_id},
    )
    return _response(row, await _slug_for(principal.organization_id))


@router.get("", response_model=IdentityProvider)
async def current(principal: CurrentPrincipal, session: TenantSession) -> IdentityProvider:
    """The stored secret is never returned. It was written once and is only
    read by the token exchange."""
    row = await repo.get_for_org(session)
    if row is None:
        raise PlimsollError(
            ErrorCode.NOT_FOUND, "No identity provider is configured for this organisation."
        )
    return _response(row, await _slug_for(principal.organization_id))


@router.get("/turning-off", response_model=TurningOff)
async def turning_off(session: TenantSession) -> TurningOff:
    """What removing it would do. Nothing changes here."""
    return TurningOff.model_validate((await repo.without_it(session, limit=50))._asdict())


@router.delete("", status_code=204)
async def remove(principal: CurrentPrincipal, session: TenantSession) -> Response:
    """Idempotent: removing what is already absent is the outcome wanted."""
    removed = await repo.delete_for_org(session)
    if removed:
        await audit.record(
            session,
            principal=principal,
            action="identity_provider.removed",
            entity_type="identity_provider",
        )
    return Response(status_code=204)
