"""Which role a group of the identity provider has, and who was found in one."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, project_id, group_name, name, role, created_at, "
    "(SELECT count(*) FROM user_groups g JOIN users u ON u.id = g.user_id "
    "  WHERE g.organization_id = group_roles.organization_id "
    "    AND g.group_name = group_roles.group_name AND u.status = 'ACTIVE' "
    "    AND g.seen_at > now() - interval '30 days') AS people"
)
# A project's own, or for no project those of the organisation.
_HERE = "project_id IS NOT DISTINCT FROM CAST(:project AS uuid) "


async def list_for(session: AsyncSession, project_id: uuid.UUID | None) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM group_roles WHERE {_HERE}"  # noqa: S608
                    "ORDER BY COALESCE(name, group_name), id"
                ),
                {"project": project_id},
            )
        ).all()
    )


async def get(
    session: AsyncSession, project_id: uuid.UUID | None, group_role_id: uuid.UUID
) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                f"SELECT {_COLUMNS} FROM group_roles WHERE {_HERE} AND id = :id"  # noqa: S608
            ),
            {"project": project_id, "id": group_role_id},
        )
    ).first()


async def add(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    project_id: uuid.UUID | None,
    group: str,
    name: str | None,
    role: str,
) -> sa.Row[Any] | None:
    """Nothing for a group that has a role there already."""
    return (
        await session.execute(
            sa.text(
                "INSERT INTO group_roles (organization_id, project_id, group_name, name, role) "  # noqa: S608
                "VALUES (:org, :project, :group, :name, :role) "
                f"ON CONFLICT ON CONSTRAINT uq_group_roles DO NOTHING RETURNING {_COLUMNS}"
            ),
            {"org": org_id, "project": project_id, "group": group, "name": name, "role": role},
        )
    ).first()


async def change(
    session: AsyncSession, group_role_id: uuid.UUID, *, name: str | None, role: str
) -> None:
    await session.execute(
        sa.text("UPDATE group_roles SET name = :name, role = :role WHERE id = :id"),
        {"id": group_role_id, "name": name, "role": role},
    )


async def remove(session: AsyncSession, group_role_id: uuid.UUID) -> None:
    """Who was in the group is forgotten with its last role, by a trigger."""
    await session.execute(sa.text("DELETE FROM group_roles WHERE id = :id"), {"id": group_role_id})


async def set_admin_group(
    session: AsyncSession, org_id: uuid.UUID, before: str | None, after: str | None
) -> None:
    """The one that the provider's settings name. Others are left as they are."""
    if before and before != after:
        await session.execute(
            sa.text(
                "DELETE FROM group_roles WHERE project_id IS NULL AND role = 'ORG_ADMIN' "
                "AND group_name = :group"
            ),
            {"group": before},
        )
    if after:
        await session.execute(
            sa.text(
                "INSERT INTO group_roles (organization_id, group_name, role) "
                "VALUES (:org, :group, 'ORG_ADMIN') "
                "ON CONFLICT ON CONSTRAINT uq_group_roles DO UPDATE SET role = EXCLUDED.role"
            ),
            {"org": org_id, "group": after},
        )


async def administrators_come_from_one(session: AsyncSession) -> bool:
    return bool(
        await session.scalar(
            sa.text(
                "SELECT EXISTS (SELECT FROM group_roles "
                "  WHERE project_id IS NULL AND role = 'ORG_ADMIN')"
            )
        )
    )


async def confirm(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    issuer: str,
    groups: list[str],
) -> None:
    """Keep those of somebody's groups that have a role here, and forget what else was
    known. The others are nobody's business, and never reach the database."""
    known = set(await session.scalars(sa.text("SELECT group_name FROM group_roles")))
    # Held until this is over, so that a role taken away at this moment also takes away
    # what is written here: whoever takes it waits, and then finds it.
    kept = sorted(
        set(
            await session.scalars(
                sa.text(
                    "SELECT group_name FROM group_roles WHERE group_name = ANY(:groups) FOR SHARE"
                ),
                {"groups": sorted(known & set(groups))},
            )
        )
    )
    await session.execute(
        sa.text("DELETE FROM user_groups WHERE user_id = :user AND group_name <> ALL(:groups)"),
        {"user": user_id, "groups": kept},
    )
    await session.execute(
        sa.text(
            "INSERT INTO user_groups (organization_id, user_id, group_name, issuer) "
            "SELECT :org, :user, unnest(CAST(:groups AS text[])), :issuer "
            "ON CONFLICT (user_id, group_name) DO UPDATE "
            "  SET seen_at = now(), issuer = EXCLUDED.issuer"
        ),
        {"org": org_id, "user": user_id, "groups": kept, "issuer": issuer},
    )


async def forget_who(session: AsyncSession, *, unless_from: str | None) -> None:
    """A group of the same name means something else at another provider."""
    await session.execute(
        sa.text("DELETE FROM user_groups WHERE issuer IS DISTINCT FROM :issuer"),
        {"issuer": unless_from},
    )
