"""The identity provider configured for an organisation."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

COLUMNS = (
    "id, organization_id, issuer, client_id, client_secret_ciphertext, "
    "client_secret_key_ref, groups_claim, admin_group, allowed_domains, enabled, created_at"
)


async def lookup_by_slug(session: AsyncSession, slug: str) -> sa.Row[Any] | None:
    """Starting a sign-in goes through the SECURITY DEFINER function: no
    organisation is known yet, so a direct read would be filtered to nothing.
    Deliberately returns no secret."""
    return (
        await session.execute(
            sa.text(
                "SELECT id, organization_id, issuer, client_id "
                "FROM auth_lookup_identity_provider(:slug)"
            ),
            {"slug": slug},
        )
    ).first()


async def get_for_org(session: AsyncSession) -> sa.Row[Any] | None:
    """Reads the table directly, so the session must already be scoped."""
    return (
        await session.execute(
            sa.text(
                "SELECT id, organization_id, issuer, client_id, client_secret_ciphertext, "
                "client_secret_key_ref, groups_claim, admin_group, allowed_domains, enabled, "
                "created_at FROM identity_providers LIMIT 1"
            )
        )
    ).first()


async def upsert(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    issuer: str,
    client_id: str,
    ciphertext: bytes,
    key_ref: str,
    groups_claim: str,
    admin_group: str | None,
    allowed_domains: list[str],
    created_by: uuid.UUID | None,
) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO identity_providers "
                "(id, organization_id, issuer, client_id, client_secret_ciphertext, "
                " client_secret_key_ref, groups_claim, admin_group, allowed_domains, created_by) "
                "VALUES (:id, :org, :issuer, :client_id, :ciphertext, :key_ref, :claim, "
                "        :admin_group, :domains, :by) "
                "ON CONFLICT (organization_id) DO UPDATE SET "
                "  issuer = EXCLUDED.issuer, client_id = EXCLUDED.client_id, "
                "  client_secret_ciphertext = EXCLUDED.client_secret_ciphertext, "
                "  client_secret_key_ref = EXCLUDED.client_secret_key_ref, "
                "  groups_claim = EXCLUDED.groups_claim, admin_group = EXCLUDED.admin_group, "
                "  allowed_domains = EXCLUDED.allowed_domains, updated_at = now() "
                "RETURNING id, organization_id, issuer, client_id, groups_claim, admin_group, "
                "          allowed_domains, enabled, created_at"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "issuer": issuer,
                "client_id": client_id,
                "ciphertext": ciphertext,
                "key_ref": key_ref,
                "claim": groups_claim,
                "admin_group": admin_group,
                "domains": allowed_domains,
                "by": created_by,
            },
        )
    ).one()


async def delete_for_org(session: AsyncSession) -> bool:
    result = await session.execute(sa.text("DELETE FROM identity_providers RETURNING id"))
    return result.first() is not None


async def find_user_by_email(session: AsyncSession, email: str) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT id, email, name, org_role, given_role, status FROM people "
                "WHERE email = lower(:email)"
            ),
            {"email": email},
        )
    ).first()


async def name_admin_group(session: AsyncSession) -> None:
    """The version before this one knows of one group, and asks it here."""
    await session.execute(
        sa.text(
            "UPDATE identity_providers i SET updated_at = now(), admin_group = ("
            "  SELECT r.group_name FROM group_roles r "
            "  WHERE r.project_id IS NULL AND r.role = 'ORG_ADMIN' "
            "  ORDER BY r.group_name = i.admin_group DESC NULLS LAST, r.created_at, r.id LIMIT 1)"
        )
    )


async def without_it(session: AsyncSession, *, limit: int) -> sa.Row[Any]:
    """Whom it would touch to have no provider any more: how many, and the first names."""
    return (
        await session.execute(
            sa.text(
                "WITH everybody AS ("
                "  SELECT p.name, p.id, p.org_role, u.password_hash IS NULL AS shut_out, "
                "    EXISTS (SELECT FROM user_groups g WHERE g.user_id = p.id "
                "      AND g.seen_at > now() - interval '30 days') AS by_group "
                "  FROM people p JOIN users u ON u.id = p.id WHERE p.status = 'ACTIVE') "
                "SELECT count(*) FILTER (WHERE shut_out) AS shut_out, "
                "  count(*) FILTER (WHERE by_group) AS roles_end, "
                "  ARRAY(SELECT name FROM everybody WHERE shut_out "
                "        ORDER BY name, id LIMIT :limit) AS shut_out_names, "
                "  ARRAY(SELECT name FROM everybody WHERE by_group "
                "        ORDER BY name, id LIMIT :limit) AS roles_end_names, "
                "  COALESCE(bool_or(org_role = 'ORG_ADMIN' AND NOT shut_out), false) "
                "    AS administrator_left "
                "FROM everybody"
            ),
            {"limit": limit},
        )
    ).one()
