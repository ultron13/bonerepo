"""Whom an identity provider means by an id of its own."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def person(session: AsyncSession, issuer: str, subject: str) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT p.id, p.email, p.given_role, p.status FROM user_identities i "
                "JOIN people p ON p.id = i.user_id "
                "WHERE i.issuer = :issuer AND i.subject = :subject"
            ),
            {"issuer": issuer, "subject": subject},
        )
    ).first()


async def of(session: AsyncSession, user_id: uuid.UUID, issuer: str) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT subject, client_id FROM user_identities "
                "WHERE user_id = :user AND issuer = :issuer"
            ),
            {"user": user_id, "issuer": issuer},
        )
    ).first()


async def know(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    issuer: str,
    subject: str,
    client_id: str,
) -> bool:
    """From now on this id is this person. False if it is somebody else's, or theirs is
    another one since a moment ago."""
    return (
        await session.execute(
            sa.text(
                "INSERT INTO user_identities "
                "  (organization_id, user_id, issuer, subject, client_id) "
                "VALUES (:org, :user, :issuer, :subject, :client) "
                "ON CONFLICT DO NOTHING RETURNING user_id"
            ),
            {
                "org": org_id,
                "user": user_id,
                "issuer": issuer,
                "subject": subject,
                "client": client_id,
            },
        )
    ).first() is not None


async def came_by(session: AsyncSession, user_id: uuid.UUID, issuer: str, client_id: str) -> None:
    """The application they were last seen in. Where ids are the same in all of them, this is
    what says that theirs holds for the one that is set now."""
    await session.execute(
        sa.text(
            "UPDATE user_identities SET client_id = :client "
            "WHERE user_id = :user AND issuer = :issuer AND client_id <> :client"
        ),
        {"user": user_id, "issuer": issuer, "client": client_id},
    )


async def forget(session: AsyncSession, user_id: uuid.UUID, issuer: str) -> None:
    await session.execute(
        sa.text("DELETE FROM user_identities WHERE user_id = :user AND issuer = :issuer"),
        {"user": user_id, "issuer": issuer},
    )


async def note_other(session: AsyncSession, user_id: uuid.UUID, issuer: str, subject: str) -> None:
    """Somebody with another id came with this person's address, for an administrator to see."""
    await session.execute(
        sa.text(
            "UPDATE user_identities SET other_subject = :subject, other_at = now() "
            "WHERE user_id = :user AND issuer = :issuer"
        ),
        {"user": user_id, "issuer": issuer, "subject": subject},
    )


async def take_other(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """The other id is theirs as well, and the one that counts now."""
    return (
        await session.execute(
            sa.text(
                "UPDATE user_identities SET subject = other_subject, other_subject = NULL, "
                "  other_at = NULL "
                "WHERE user_id = :user AND other_subject IS NOT NULL RETURNING user_id"
            ),
            {"user": user_id},
        )
    ).first() is not None


async def drop_other(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(
        sa.text(
            "UPDATE user_identities SET other_subject = NULL, other_at = NULL WHERE user_id = :user"
        ),
        {"user": user_id},
    )
