from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.session import whole_organization


async def for_project(session: AsyncSession, project_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT id, target_allowlist, max_virtual_users, max_duration_seconds "
                "FROM projects WHERE id = :id"
            ),
            {"id": project_id},
        )
    ).first()


async def replace(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    targets: list[str] | None,
    max_virtual_users: int | None,
    max_duration_seconds: int | None,
) -> None:
    await session.execute(
        sa.text(
            "UPDATE projects SET target_allowlist = CAST(:targets AS jsonb), "
            "  max_virtual_users = :users, max_duration_seconds = :seconds, updated_at = now() "
            "WHERE id = :id"
        ),
        {
            "id": project_id,
            "targets": None if targets is None else json.dumps(targets),
            "users": max_virtual_users,
            "seconds": max_duration_seconds,
        },
    )


async def users_in_use(session: AsyncSession, project_id: uuid.UUID | None = None) -> int:
    """Held by runs that have not ended, in one project or the whole organisation."""
    async with whole_organization(session):
        value: int | None = await session.scalar(
            sa.text(
                "SELECT COALESCE(SUM(rg.assigned_users), 0) FROM run_generators rg "
                "JOIN test_runs r ON r.id = rg.run_id "
                "WHERE r.status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED') "
                "  AND (CAST(:project AS uuid) IS NULL OR r.project_id = :project)"
            ),
            {"project": project_id},
        )
    return int(value or 0)


async def lock(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Held until the run is written: two started together would each see room."""
    await session.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"limits:{org_id}"},
    )
