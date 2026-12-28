from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.session import whole_organization
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import members, organizations
from plimsoll_api.repositories import projects as repo
from plimsoll_api.security.roles import Permission, held_by, held_everywhere, held_in_project
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.projects import ProjectCreate, ProjectUpdate

UPDATABLE = {"name", "description", "environment", "tags"}


async def create(session: AsyncSession, principal: AccessClaims, body: ProjectCreate) -> Any:
    if principal.for_projects:
        # It would make a project that it cannot see.
        raise PlimsollError(
            ErrorCode.PERMISSION_DENIED, "An API key for some projects cannot make another."
        )
    access = await organizations.new_projects(session)
    try:
        # A closed one is nobody's to see until it has a member, and the database refuses a
        # row that whoever writes it could not read. The next statement makes them one.
        async with whole_organization(session):
            row = await repo.insert(
                session,
                org_id=principal.organization_id,
                created_by=principal.user_id,
                name=body.name,
                project_key=body.project_key,
                description=body.description,
                environment=body.environment,
                tags=body.tags,
                access=access,
            )
    except IntegrityError as exc:
        raise PlimsollError(
            ErrorCode.CONFLICT, f"A project with key {body.project_key} already exists."
        ) from exc
    if principal.user_id is not None:
        await members.add(
            session,
            org_id=principal.organization_id,
            project_id=row.id,
            user_id=principal.user_id,
            role="PROJECT_ADMIN",
        )
    await audit.record(
        session,
        principal=principal,
        action="project.created",
        entity_type="project",
        entity_id=row.id,
        metadata={"projectKey": body.project_key, "access": access},
    )
    return row


async def require(session: AsyncSession, project_id: uuid.UUID) -> Any:
    """A project in another organisation is invisible under row-level security,
    so absent and forbidden are the same 404: confirming that an identifier
    exists elsewhere is itself a leak."""
    row = await repo.get(session, project_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such project.")
    return row


async def permissions(
    session: AsyncSession, principal: AccessClaims, rows: Sequence[Any]
) -> dict[uuid.UUID, frozenset[Permission]]:
    """What this principal may do in each of these projects."""
    held = held_by(principal)
    if held_everywhere(principal) or principal.user_id is None:
        return {row.id: held for row in rows}
    roles = await members.roles_of(session, principal.user_id, [row.id for row in rows])
    return {row.id: held_in_project(held, row.access, roles.get(row.id)) for row in rows}


async def update(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID, body: ProjectUpdate
) -> Any:
    current = await require(session, project_id)
    changes = {
        column: value
        for column, value in body.model_dump(exclude_unset=True).items()
        if column in UPDATABLE
    }
    if not changes:
        return current

    row = await repo.update(session, project_id, changes)
    await audit.record(
        session,
        principal=principal,
        action="project.updated",
        entity_type="project",
        entity_id=project_id,
        metadata={"fields": sorted(changes)},
    )
    return row


async def archive(session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID) -> None:
    """Archiving an archived project writes no second audit row: repeating a
    delete has no side effect."""
    await require(session, project_id)
    if await repo.archive(session, project_id):
        await audit.record(
            session,
            principal=principal,
            action="project.deleted",
            entity_type="project",
            entity_id=project_id,
        )
