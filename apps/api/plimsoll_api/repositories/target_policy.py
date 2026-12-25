from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, version, allowlist, allowed_elements, max_virtual_users, max_duration_seconds, "
    "projects_need_targets, created_at"
)


async def current(session: AsyncSession) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM target_policies "  # noqa: S608
                "ORDER BY version DESC LIMIT 1"
            )
        )
    ).first()


async def insert_next_version(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    created_by: uuid.UUID | None,
    allowlist: list[str],
    allowed_elements: list[str],
    max_virtual_users: int | None,
    max_duration_seconds: int | None,
    projects_need_targets: bool,
) -> sa.Row[Any]:
    """Rows are immutable: a change is a new version, so a historical run can
    resolve what was permitted when it ran.

    The version comes from MAX(version) over rows this organisation can see,
    which row-level security has already scoped for us.
    """
    return (
        await session.execute(
            sa.text(
                "INSERT INTO target_policies "  # noqa: S608
                "(id, organization_id, version, allowlist, allowed_elements, "
                " max_virtual_users, max_duration_seconds, projects_need_targets, created_by) "
                "SELECT :id, :org, COALESCE(MAX(version), 0) + 1, CAST(:allowlist AS jsonb), "
                "  CAST(:elements AS jsonb), CAST(:users AS integer), CAST(:seconds AS integer), "
                "  CAST(:need AS boolean), :by "
                "FROM target_policies "
                f"RETURNING {_COLUMNS}"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "allowlist": json.dumps(allowlist),
                "elements": json.dumps(allowed_elements),
                "users": max_virtual_users,
                "seconds": max_duration_seconds,
                "need": projects_need_targets,
                "by": created_by,
            },
        )
    ).one()
