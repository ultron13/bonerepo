"""Reads come in two shapes: the four columns the API may show, and the
material only server-side callers may hold. Keeping them in separate queries
means a DTO cannot accidentally be built from a row carrying ciphertext.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def insert(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    created_by: uuid.UUID | None,
    name: str,
    kind: str,
    ciphertext: bytes,
    key_ref: str,
    allowed_host: str | None = None,
) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO credentials "
                "(id, organization_id, name, kind, ciphertext, key_ref, created_by, "
                " allowed_host) "
                "VALUES (:id, :org, :name, :kind, :ciphertext, :key_ref, :by, :host) "
                "RETURNING id, name, kind, created_at"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "name": name,
                "kind": kind,
                "ciphertext": ciphertext,
                "key_ref": key_ref,
                "by": created_by,
                "host": allowed_host,
            },
        )
    ).one()


async def get(session: AsyncSession, credential_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text("SELECT id, name, kind, created_at FROM credentials WHERE id = :id"),
            {"id": credential_id},
        )
    ).first()


async def list_page(
    session: AsyncSession, *, limit: int, after: tuple[datetime, uuid.UUID] | None
) -> list[sa.Row[Any]]:
    parameters: dict[str, Any] = {"limit": limit}
    if after is None:
        statement = sa.text(
            "SELECT id, name, kind, created_at FROM credentials "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
    else:
        statement = sa.text(
            "SELECT id, name, kind, created_at FROM credentials "
            "WHERE (created_at, id) < (:after_at, :after_id) "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
        parameters["after_at"], parameters["after_id"] = after
    return list((await session.execute(statement, parameters)).all())


async def secret_material(session: AsyncSession, credential_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT organization_id, name, ciphertext, key_ref, kind, allowed_host "
                "FROM credentials WHERE id = :id"
            ),
            {"id": credential_id},
        )
    ).first()


async def by_name(session: AsyncSession, name: str) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT id, organization_id, name, ciphertext, key_ref, kind "
                "FROM credentials WHERE name = :name"
            ),
            {"name": name},
        )
    ).first()


async def variable_material(session: AsyncSession) -> list[sa.Row[Any]]:
    """Every VARIABLE credential, for the one caller that needs them all.

    Preflight resolves a plan's target host from these, and cannot know which
    names a plan references until it has read the plan -- by which time the
    transaction is closed, because reading it means talking to Git.
    """
    result = await session.execute(
        sa.text(
            "SELECT organization_id, name, ciphertext, key_ref FROM credentials "
            "WHERE kind = 'VARIABLE' ORDER BY name"
        )
    )
    return list(result.all())


async def claim_host(session: AsyncSession, credential_id: uuid.UUID, host: str) -> str | None:
    """The host this credential is bound to, binding it now if it is not yet."""
    value: str | None = await session.scalar(
        sa.text(
            "UPDATE credentials SET allowed_host = COALESCE(allowed_host, :host) "
            "WHERE id = :id AND kind <> 'VARIABLE' RETURNING allowed_host"
        ),
        {"id": credential_id, "host": host},
    )
    return value


async def replace_material(
    session: AsyncSession, credential_id: uuid.UUID, ciphertext: bytes, key_ref: str
) -> None:
    await session.execute(
        sa.text("UPDATE credentials SET ciphertext = :c, key_ref = :k WHERE id = :id"),
        {"id": credential_id, "c": ciphertext, "k": key_ref},
    )


async def all_material(session: AsyncSession) -> list[sa.Row[Any]]:
    """For re-encryption only: locked, so a concurrent delete waits."""
    result = await session.execute(
        sa.text(
            "SELECT id, organization_id, name, ciphertext, key_ref FROM credentials "
            "ORDER BY id FOR UPDATE"
        )
    )
    return list(result.all())


async def referencing_repos(session: AsyncSession, credential_id: uuid.UUID) -> list[str]:
    result = await session.execute(
        sa.text(
            "SELECT name FROM script_repos WHERE credential_id = :id "
            "OR verdict_credential_id = :id ORDER BY name"
        ),
        {"id": credential_id},
    )
    return [row.name for row in result.all()]


async def delete(session: AsyncSession, credential_id: uuid.UUID) -> bool:
    row = (
        await session.execute(
            sa.text("DELETE FROM credentials WHERE id = :id RETURNING id"), {"id": credential_id}
        )
    ).first()
    return row is not None
