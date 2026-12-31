from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import organizations
from plimsoll_api.repositories.users import PROVIDER_ONLY


async def insert_family(
    session: AsyncSession,
    family_id: uuid.UUID,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    token_hash: str,
    expires_at: datetime,
    by_sign_on: bool,
) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO refresh_token_families "
            "(id, organization_id, user_id, current_hash, expires_at, by_sign_on) "
            "VALUES (:id, :org, :user, :hash, :expires, :by_sign_on)"
        ),
        {
            "id": family_id,
            "org": org_id,
            "user": user_id,
            "hash": token_hash,
            "expires": expires_at,
            "by_sign_on": by_sign_on,
        },
    )


async def find_by_hash(session: AsyncSession, token_hash: str) -> sa.Row[Any] | None:
    """Locks the family, so two requests presenting one token cannot both rotate
    it: the second waits, and then finds it already replaced."""
    return (
        await session.execute(
            sa.text(
                "SELECT id, user_id, organization_id, current_hash, revoked_at, expires_at "
                "FROM refresh_token_families WHERE current_hash = :hash FOR UPDATE"
            ),
            {"hash": token_hash},
        )
    ).first()


async def find_family(session: AsyncSession, family_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text("SELECT id, revoked_at FROM refresh_token_families WHERE id = :id"),
            {"id": family_id},
        )
    ).first()


async def confirmed_until(session: AsyncSession, family_id: uuid.UUID) -> sa.Row[Any]:
    """Until when the provider's word for this session is good, or null for somebody whose
    password is enough. One that began with a password counts as well, for whom the provider is
    the only way in by now. And where to get its word again, if there still is a provider."""
    return (
        await session.execute(
            sa.text(
                "SELECT CASE WHEN f.by_sign_on OR u.password_hash IS NULL OR " + PROVIDER_ONLY + " "  # noqa: S608
                "  THEN f.created_at + make_interval(hours => :hours) END AS until, "
                "  (SELECT o.slug FROM organizations o JOIN identity_providers i "
                "     ON i.organization_id = o.id AND i.enabled "
                "   WHERE o.id = f.organization_id) AS slug "
                "FROM refresh_token_families f JOIN users u ON u.id = f.user_id "
                "WHERE f.id = :id"
            ),
            {"id": family_id, "hours": await organizations.sign_in_hours(session)},
        )
    ).one()


async def replace_hash(session: AsyncSession, family_id: uuid.UUID, token_hash: str) -> None:
    await session.execute(
        sa.text("UPDATE refresh_token_families SET current_hash = :hash WHERE id = :id"),
        {"hash": token_hash, "id": family_id},
    )


async def replaced_just_now(
    session: AsyncSession, token_hash: str, grace_seconds: int
) -> sa.Row[Any] | None:
    """The live family, when this token was the one immediately before its
    current one and was replaced only moments ago.

    Two tabs waking together present the same cookie. The second is a moment
    behind rather than stolen, and signing the person out for it would teach
    them to ignore the thing that catches a real theft.
    """
    return (
        await session.execute(
            sa.text(
                "SELECT f.id, f.user_id, f.organization_id, f.revoked_at, f.expires_at "
                "FROM refresh_token_families f "
                "JOIN refresh_token_history mine ON mine.family_id = f.id "
                "WHERE mine.token_hash = :hash AND f.revoked_at IS NULL "
                "  AND (SELECT count(*) FROM refresh_token_history later "
                "       WHERE later.family_id = f.id AND later.created_at > mine.created_at) = 1 "
                "  AND (SELECT max(later.created_at) FROM refresh_token_history later "
                "       WHERE later.family_id = f.id) "
                "      > clock_timestamp() - make_interval(secs => :grace) "
                "FOR UPDATE OF f"
            ),
            {"hash": token_hash, "grace": grace_seconds},
        )
    ).first()


async def revoke_family_containing(session: AsyncSession, token_hash: str) -> uuid.UUID | None:
    """Revoke by *previous* hash. Reuse of a consumed token is the theft signal.
    Says whose live family it was, or nothing if there was none to revoke."""
    result = await session.execute(
        sa.text(
            "UPDATE refresh_token_families SET revoked_at = now() "
            "WHERE revoked_at IS NULL AND id = "
            "(SELECT family_id FROM refresh_token_history WHERE token_hash = :hash) "
            "RETURNING user_id"
        ),
        {"hash": token_hash},
    )
    ended: uuid.UUID | None = result.scalar_one_or_none()
    return ended


async def organization_for_token(session: AsyncSession, token_hash: str) -> uuid.UUID | None:
    """Resolve the organisation of a presented token before any scope is set.

    Goes through the SECURITY DEFINER function: the family and history tables
    are policy-protected, and a refresh request carries no principal yet.
    """
    org_id: uuid.UUID | None = await session.scalar(
        sa.text("SELECT auth_org_for_refresh(:hash)"), {"hash": token_hash}
    )
    return org_id


async def record_history(
    session: AsyncSession, family_id: uuid.UUID, org_id: uuid.UUID, token_hash: str
) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO refresh_token_history "
            "(token_hash, family_id, organization_id, created_at) "
            "VALUES (:hash, :family, :org, clock_timestamp())"
        ),
        {"hash": token_hash, "family": family_id, "org": org_id},
    )
