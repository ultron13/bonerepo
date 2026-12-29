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
    project_id: uuid.UUID | None = None,
    host_keys: list[str] | None = None,
) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO credentials "
                "(id, organization_id, name, kind, ciphertext, key_ref, created_by, "
                " allowed_host, project_id, host_keys) "
                "VALUES (:id, :org, :name, :kind, :ciphertext, :key_ref, :by, :host, "
                "        :project, CAST(:host_keys AS text[])) "
                "RETURNING id, name, kind, project_id, host_keys, created_at"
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
                "project": project_id,
                "host_keys": host_keys,
            },
        )
    ).one()


async def get(session: AsyncSession, credential_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT id, name, kind, project_id, host_keys, created_at "
                "FROM credentials WHERE id = :id"
            ),
            {"id": credential_id},
        )
    ).first()


async def list_page(
    session: AsyncSession,
    *,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
    usable_in: uuid.UUID | None = None,
    shared: bool = True,
) -> list[sa.Row[Any]]:
    """`usable_in`: those of that project, and the shared ones. Not `shared`: without the
    shared ones."""
    where, parameters = ["TRUE"], dict[str, Any](limit=limit)
    if usable_in is not None:
        where.append("(project_id IS NULL OR project_id = :project)")
        parameters["project"] = usable_in
    if not shared:
        where.append("project_id IS NOT NULL")
    if after is not None:
        where.append("(created_at, id) < (:after_at, :after_id)")
        parameters["after_at"], parameters["after_id"] = after
    statement = sa.text(
        "SELECT id, name, kind, project_id, host_keys, created_at FROM credentials "  # noqa: S608
        f"WHERE {' AND '.join(where)} ORDER BY created_at DESC, id DESC LIMIT :limit"
    )
    return list((await session.execute(statement, parameters)).all())


async def usable(
    session: AsyncSession, credential_id: uuid.UUID, project_id: uuid.UUID
) -> sa.Row[Any] | None:
    """With its material, if something in this project may use it: another project's is
    not there, whoever asks."""
    return (
        await session.execute(
            sa.text(
                "SELECT organization_id, project_id, name, ciphertext, key_ref, kind, "
                "       allowed_host, host_keys "
                "FROM credentials WHERE id = :id "
                "AND (project_id IS NULL OR project_id = :project)"
            ),
            {"id": credential_id, "project": project_id},
        )
    ).first()


async def variable_material(session: AsyncSession, project_id: uuid.UUID) -> list[sa.Row[Any]]:
    """Every VARIABLE that a plan of this project may read, one for each name. Its own
    comes before a shared one.

    Preflight resolves a plan's target host from these, and cannot know which
    names a plan references until it has read the plan -- by which time the
    transaction is closed, because reading it means talking to Git.
    """
    result = await session.execute(
        sa.text(
            "SELECT DISTINCT ON (name) organization_id, project_id, name, ciphertext, key_ref "
            "FROM credentials "
            "WHERE kind = 'VARIABLE' AND (project_id IS NULL OR project_id = :project) "
            "ORDER BY name, project_id NULLS LAST"
        ),
        {"project": project_id},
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


async def keep_host_keys(
    session: AsyncSession, credential_id: uuid.UUID, keys: list[str]
) -> list[str] | None:
    """The keys its host is known by, which are these if it was not known. None if the
    credential is gone."""
    return (
        await session.execute(
            sa.text(
                "UPDATE credentials SET host_keys = COALESCE(host_keys, CAST(:keys AS text[])) "
                "WHERE id = :id AND kind = 'GIT_SSH_KEY' RETURNING host_keys"
            ),
            {"id": credential_id, "keys": keys},
        )
    ).scalar_one_or_none()


async def forget_host_keys(session: AsyncSession, credential_id: uuid.UUID) -> bool:
    row = (
        await session.execute(
            sa.text(
                "UPDATE credentials SET host_keys = NULL "
                "WHERE id = :id AND host_keys IS NOT NULL RETURNING id"
            ),
            {"id": credential_id},
        )
    ).first()
    return row is not None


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
