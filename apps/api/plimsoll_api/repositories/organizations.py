"""The organisation row, and the first user inside it."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def slug_taken(session: AsyncSession, slug: str) -> bool:
    """Asked through the pre-authentication lookup, because organisations are
    scoped to themselves: a session bound to the new organisation cannot see
    any other one's row, so a direct read would always say the slug is free."""
    found = (
        await session.execute(sa.text("SELECT 1 FROM auth_slug_taken(:slug)"), {"slug": slug})
    ).first()
    return found is not None


async def insert(session: AsyncSession, *, org_id: uuid.UUID, name: str, slug: str) -> None:
    await session.execute(
        sa.text("INSERT INTO organizations (id, name, slug) VALUES (:id, :name, :slug)"),
        {"id": org_id, "name": name, "slug": slug},
    )


async def insert_first_admin(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    email: str,
    name: str,
    password_hash: str,
) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO users (id, organization_id, email, name, org_role, password_hash, "
            "                   password_temporary) "
            "VALUES (:id, :org, lower(:email), :name, 'ORG_ADMIN', :hash, true)"
        ),
        {"id": user_id, "org": org_id, "email": email, "name": name, "hash": password_hash},
    )


async def new_projects(session: AsyncSession) -> str:
    """Whether a project begins open. It does until somebody says otherwise."""
    found: str | None = await session.scalar(
        sa.text("SELECT settings ->> 'newProjects' FROM organizations")
    )
    return found or "ORGANIZATION"


async def sign_in_role(session: AsyncSession) -> str:
    """What somebody is whom nobody gave a role, and no group of theirs either."""
    found: str | None = await session.scalar(
        sa.text("SELECT settings ->> 'signInRole' FROM organizations")
    )
    return found or "VIEWER"


async def sign_in_hours(session: AsyncSession) -> int:
    """After how many hours a provider is asked again who somebody is. Until an administrator
    says: twelve as soon as a group has a role, because leaving it counts only then, and
    else the fourteen days that a session lasts."""
    return int(
        await session.scalar(
            sa.text(
                "SELECT COALESCE(CAST(settings ->> 'signInHours' AS int), "
                "  CASE WHEN EXISTS (SELECT FROM group_roles) THEN 12 ELSE 336 END) "
                "FROM organizations"
            )
        )
        or 12
    )


async def set_sign_in_hours(session: AsyncSession, hours: int) -> None:
    await session.execute(
        sa.text(
            "UPDATE organizations SET updated_at = now(), "
            "  settings = settings || jsonb_build_object('signInHours', CAST(:hours AS int))"
        ),
        {"hours": hours},
    )


async def set_sign_in_role(session: AsyncSession, role: str) -> None:
    await session.execute(
        sa.text(
            "UPDATE organizations SET updated_at = now(), "
            "  settings = settings || jsonb_build_object('signInRole', CAST(:role AS text))"
        ),
        {"role": role},
    )
    await session.execute(
        sa.text("UPDATE users SET org_role = :role, updated_at = now() WHERE NOT org_role_by_hand"),
        {"role": role},
    )


async def set_new_projects(session: AsyncSession, access: str) -> None:
    await session.execute(
        sa.text(
            "UPDATE organizations SET updated_at = now(), "
            "  settings = settings || jsonb_build_object('newProjects', CAST(:access AS text))"
        ),
        {"access": access},
    )


async def slug(session: AsyncSession) -> str:
    """Of the organisation that the session is for."""
    return str(
        await session.scalar(
            sa.text(
                "SELECT slug FROM organizations "
                "WHERE id = current_setting('app.current_org_id')::uuid"
            )
        )
    )
