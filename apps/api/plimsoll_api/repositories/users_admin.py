"""Reads and writes of the user directory, all organisation-scoped.

Separate from `repositories.users`, which serves authentication and runs
before an organisation is known. Everything here runs inside a tenant session,
so row-level security is what confines it rather than a WHERE clause.

What somebody holds is read from the view `people`, which puts the role that was given by
hand and those of their groups together. `users` holds only the first.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories.users import PROVIDER_ONLY

_SELECT = (
    "SELECT id, email, name, org_role, given_role, group_names, status, created_at, "  # noqa: S608
    "  (SELECT " + PROVIDER_ONLY + " FROM users u WHERE u.id = people.id) AS provider_only, "
    "  (SELECT max(g.seen_at) FROM user_groups g WHERE g.user_id = people.id) AS groups_seen_at, "
    "  (SELECT max(i.other_at) FROM user_identities i WHERE i.user_id = people.id) AS other_at "
    "FROM people "
)


async def list_users(session: AsyncSession) -> list[sa.Row[Any]]:
    return list((await session.execute(sa.text(_SELECT + "ORDER BY created_at, id"))).all())


async def get(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any] | None:
    return (await session.execute(sa.text(_SELECT + "WHERE id = :id"), {"id": user_id})).first()


async def insert(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    email: str,
    name: str,
    org_role: str,
    # None for a user who signs in through an identity provider: there is no
    # local credential, and `authenticate` refuses a NULL password_hash.
    password_hash: str | None,
    # Not for somebody who only signed in: nobody chose their role.
    by_hand: bool = True,
) -> sa.Row[Any]:
    await session.execute(
        sa.text(
            "INSERT INTO users (id, organization_id, email, name, org_role, "
            "                   org_role_by_hand, password_hash, password_temporary, status) "
            "VALUES (:id, :org, lower(:email), :name, :role, :by_hand, CAST(:hash AS text), "
            # Whoever writes one here made it for somebody else.
            "        CAST(:hash AS text) IS NOT NULL, 'ACTIVE')"
        ),
        {
            "id": user_id,
            "org": org_id,
            "email": email,
            "name": name,
            "role": org_role,
            "by_hand": by_hand,
            "hash": password_hash,
        },
    )
    row = await get(session, user_id)
    assert row is not None  # Written a moment ago, in this transaction.
    return row


async def set_role(
    session: AsyncSession, user_id: uuid.UUID, org_role: str, *, by_hand: bool = True
) -> sa.Row[Any] | None:
    await session.execute(
        sa.text(
            "UPDATE users SET org_role = :role, org_role_by_hand = :by_hand, "
            "  updated_at = now() WHERE id = :id"
        ),
        {"id": user_id, "role": org_role, "by_hand": by_hand},
    )
    return await get(session, user_id)


async def set_status(session: AsyncSession, user_id: uuid.UUID, status: str) -> sa.Row[Any] | None:
    await session.execute(
        sa.text("UPDATE users SET status = :status, updated_at = now() WHERE id = :id"),
        {"id": user_id, "status": status},
    )
    return await get(session, user_id)


async def one_at_a_time(session: AsyncSession) -> None:
    """Held until the transaction is over, by whatever may take administration from
    somebody, and taken before anything about them is read.

    Two administrators who remove each other at the same moment each counted the other as
    still there, and both were removed.
    """
    await session.execute(
        sa.text(
            "SELECT pg_advisory_xact_lock("
            "  hashtextextended('administrators:' || current_setting('app.current_org_id'), 0))"
        )
    )


async def count_active_admins(session: AsyncSession, *, excluding: uuid.UUID | None = None) -> int:
    """How many administrators there are, or would remain without this one."""
    return int(
        (
            await session.execute(
                sa.text(
                    "SELECT count(*) FROM people WHERE org_role = 'ORG_ADMIN' "
                    "AND status = 'ACTIVE' AND id IS DISTINCT FROM CAST(:id AS uuid)"
                ),
                {"id": excluding},
            )
        ).scalar_one()
    )


async def revoke_all_refresh_tokens(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Every live session this user holds, ended now.

    Without this, deactivation only stops new sign-ins while existing refresh
    tokens keep minting access tokens for their full lifetime.
    """
    await session.execute(
        sa.text(
            "UPDATE refresh_token_families SET revoked_at = now() "
            "WHERE user_id = :id AND revoked_at IS NULL"
        ),
        {"id": user_id},
    )


async def set_email(session: AsyncSession, user_id: uuid.UUID, email: str) -> bool:
    """False if somebody has that address already, here or in another organisation."""
    try:
        async with session.begin_nested():
            await session.execute(
                sa.text(
                    "UPDATE users SET email = lower(:email), updated_at = now() WHERE id = :id"
                ),
                {"id": user_id, "email": email},
            )
    except IntegrityError:
        return False
    return True
