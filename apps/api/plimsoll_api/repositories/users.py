from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def accounts_of(session: AsyncSession, email: str) -> Sequence[sa.Row[Any]]:
    """Everybody who has this address, one at most in each organisation. Through a SECURITY
    DEFINER function: no organisation is known yet, so a direct read of `users` would be
    filtered to nothing."""
    return (
        await session.execute(
            sa.text(
                "SELECT id, organization_id, password_hash, status, organization_slug, "
                "  organization_name FROM auth_accounts_of(:email)"
            ),
            {"email": email},
        )
    ).all()


async def get_profile(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any] | None:
    """With the role that counts, given by hand or by a group. The session must already
    be scoped to the principal's organisation."""
    return (
        await session.execute(
            sa.text(
                "SELECT id, email, name, org_role, status, organization_id "
                "FROM people WHERE id = :id"
            ),
            {"id": user_id},
        )
    ).first()


# For whom the identity provider is the only way in. An administrator whose role somebody gave
# by hand keeps their password beside it: a provider that broke could otherwise never be mended,
# because whoever may mend it has to sign in through it.
PROVIDER_ONLY = (
    "EXISTS (SELECT 1 FROM identity_providers p WHERE p.enabled AND ("
    "  u.password_hash IS NULL"
    "  OR EXISTS (SELECT 1 FROM user_identities i WHERE i.user_id = u.id AND i.issuer = p.issuer)"
    "  AND NOT (u.org_role = 'ORG_ADMIN' AND u.org_role_by_hand)))"
)


async def credentials(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any] | None:
    """How somebody signs in. The hash is for comparing, and goes no further than a service."""
    return (
        await session.execute(
            sa.text(
                "SELECT u.email, u.password_hash, u.password_temporary, "  # noqa: S608
                + PROVIDER_ONLY
                + " AS provider_only FROM users u WHERE u.id = :id"
            ),
            {"id": user_id},
        )
    ).first()


async def set_password(
    session: AsyncSession,
    user_id: uuid.UUID,
    password_hash: str,
    *,
    is_temporary: bool = False,
    instead_of: str | None = None,
) -> bool:
    """`instead_of` is the one it was checked against. False if that is not theirs any more."""
    changed = await session.execute(
        sa.text(
            "UPDATE users SET password_hash = :hash, password_temporary = :temporary, "
            "  updated_at = now() "
            "WHERE id = :id AND password_hash IS NOT DISTINCT FROM "
            "  coalesce(CAST(:was AS text), password_hash) RETURNING id"
        ),
        {"id": user_id, "hash": password_hash, "temporary": is_temporary, "was": instead_of},
    )
    return changed.first() is not None
