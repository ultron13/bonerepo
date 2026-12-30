"""Who is in a project, and what decides what somebody may do there.

What somebody holds is asked of the view `project_roles`: members that were added by hand
and people of a group together. The table `project_members` is only what was given by hand,
and only what changes that reads it. The view `people` is the same for the organisation.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

# What a route's address may name, and the table that says which project it is in.
OF = {
    "project_id": "projects",
    "test_id": "performance_tests",
    "run_id": "test_runs",
    "schedule_id": "schedules",
    "repo_id": "script_repos",
    "version_id": "script_versions",
}

_SELECT = (
    "SELECT m.user_id, m.role, m.given_role, m.group_names, m.created_at, "
    "       u.name, u.email, u.status, u.org_role "
    "FROM project_roles m JOIN people u ON u.id = m.user_id "
)


async def standing(
    session: AsyncSession, of: str, entity_id: uuid.UUID, user_id: uuid.UUID | None
) -> sa.Row[Any] | None:
    """The project of something, whether it is open, and this person's role in it. Nothing
    if this session cannot see it."""
    project = "x.id" if of == "project_id" else "x.project_id"
    return (
        await session.execute(
            sa.text(
                "SELECT p.id, p.access, m.role "  # noqa: S608
                f"FROM {OF[of]} x JOIN projects p ON p.id = {project} "
                "LEFT JOIN project_roles m ON m.project_id = p.id AND m.user_id = :user "
                "WHERE x.id = :id"
            ),
            {"id": entity_id, "user": user_id},
        )
    ).first()


async def roles_of(
    session: AsyncSession, user_id: uuid.UUID, project_ids: list[uuid.UUID] | None = None
) -> dict[uuid.UUID, str]:
    """This person's role in each of these projects, or in all of them."""
    rows = await session.execute(
        sa.text(
            "SELECT project_id, role FROM project_roles WHERE user_id = :user "
            "AND (CAST(:projects AS uuid[]) IS NULL OR project_id = ANY(:projects))"
        ),
        {"user": user_id, "projects": project_ids},
    )
    return {row.project_id: row.role for row in rows}


async def list_for(session: AsyncSession, project_id: uuid.UUID) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(_SELECT + "WHERE m.project_id = :project ORDER BY u.name, u.id"),
                {"project": project_id},
            )
        ).all()
    )


async def get(
    session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID
) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(_SELECT + "WHERE m.project_id = :project AND m.user_id = :user"),
            {"project": project_id, "user": user_id},
        )
    ).first()


async def user_called(session: AsyncSession, email: str) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.text("SELECT id FROM users WHERE email = lower(:email)"), {"email": email}
    )
    return found


async def add(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
) -> bool:
    """False for somebody who was added already."""
    row = (
        await session.execute(
            sa.text(
                "INSERT INTO project_members (organization_id, project_id, user_id, role) "
                "VALUES (:org, :project, :user, :role) "
                "ON CONFLICT (project_id, user_id) DO NOTHING RETURNING user_id"
            ),
            {"org": org_id, "project": project_id, "user": user_id, "role": role},
        )
    ).first()
    return row is not None


async def set_role(
    session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID, role: str
) -> None:
    await session.execute(
        sa.text(
            "UPDATE project_members SET role = :role "
            "WHERE project_id = :project AND user_id = :user"
        ),
        {"project": project_id, "user": user_id, "role": role},
    )


async def remove(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> None:
    await session.execute(
        sa.text("DELETE FROM project_members WHERE project_id = :project AND user_id = :user"),
        {"project": project_id, "user": user_id},
    )


async def without_membership(
    session: AsyncSession, project_id: uuid.UUID, *, limit: int
) -> tuple[int, list[str]]:
    """Who sees this project only because it is open: how many, and the first names."""
    rows = (
        await session.execute(
            sa.text(
                "SELECT u.name, count(*) OVER () AS every FROM people u "
                "WHERE u.status = 'ACTIVE' AND u.org_role NOT IN ('ORG_ADMIN', 'GUEST') "
                "AND NOT EXISTS (SELECT FROM project_roles m "
                "  WHERE m.user_id = u.id AND m.project_id = :project) "
                "ORDER BY u.name, u.id LIMIT :limit"
            ),
            {"project": project_id, "limit": limit},
        )
    ).all()
    return (int(rows[0].every) if rows else 0), [row.name for row in rows]


async def schedules(session: AsyncSession, project_id: uuid.UUID) -> list[sa.Row[Any]]:
    """The ones that are on, and what the person whose they are holds."""
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT t.name, u.org_role, m.role FROM schedules s "
                    "JOIN performance_tests t ON t.id = s.performance_test_id "
                    "JOIN people u ON u.id = s.runs_as "
                    "LEFT JOIN project_roles m "
                    "  ON m.project_id = s.project_id AND m.user_id = s.runs_as "
                    "WHERE s.project_id = :project AND s.enabled ORDER BY t.name, s.id"
                ),
                {"project": project_id},
            )
        ).all()
    )


async def goes_on(session: AsyncSession, project_id: uuid.UUID) -> list[sa.Row[Any]]:
    """What reaches this project's results without being a member of it."""
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT 'API_KEY' AS kind, name FROM api_keys "
                    "  WHERE project_ids IS NULL AND revoked_at IS NULL "
                    "    AND (expires_at IS NULL OR expires_at > now()) "
                    "UNION ALL SELECT 'WEBHOOK', url FROM webhook_subscriptions "
                    "  WHERE status = 'ACTIVE' AND (project_id IS NULL OR project_id = :project) "
                    "UNION ALL SELECT 'NOTIFICATION', name FROM notification_channels "
                    "  WHERE project_id IS NULL OR project_id = :project "
                    "UNION ALL SELECT 'DESTINATION', name FROM result_destinations "
                    "UNION ALL SELECT 'GITHUB', name FROM script_repos "
                    "  WHERE project_id = :project AND status = 'ACTIVE' "
                    "    AND verdict_credential_id IS NOT NULL "
                    "ORDER BY 1, 2"
                ),
                {"project": project_id},
            )
        ).all()
    )


async def shared_secrets(session: AsyncSession, project_id: uuid.UUID) -> list[str]:
    """Those that its repositories use, and that its plans read when they last ran or were
    pinned. Any other project's plan can read them too."""
    return list(
        await session.scalars(
            sa.text(
                "WITH used AS ("
                "  SELECT jsonb_array_elements_text(v.metadata -> 'variables') AS name "
                "  FROM script_versions v WHERE v.project_id = :project "
                "  UNION SELECT jsonb_array_elements_text(plan -> 'variables') FROM ("
                "    SELECT DISTINCT ON (performance_test_id) configuration_snapshot AS said "
                "    FROM test_runs WHERE project_id = :project "
                "    ORDER BY performance_test_id, created_at DESC) last, "
                "    jsonb_array_elements(last.said -> 'plans') plan) "
                "SELECT c.name FROM credentials c WHERE c.project_id IS NULL AND ("
                "  EXISTS (SELECT FROM script_repos s WHERE s.project_id = :project "
                "    AND s.status = 'ACTIVE' "
                "    AND c.id IN (s.credential_id, s.verdict_credential_id)) "
                "  OR (c.kind = 'VARIABLE' AND c.name IN (SELECT name FROM used) "
                "    AND NOT EXISTS (SELECT FROM credentials own "
                "      WHERE own.project_id = :project AND own.name = c.name))) "
                "ORDER BY c.name"
            ),
            {"project": project_id},
        )
    )
