"""Adding people to a project, and closing it to everybody else."""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlsplit

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import members as repo
from plimsoll_api.repositories import projects as projects_repo
from plimsoll_api.security.roles import CLOSED, GUEST, Permission, held_in_project, permissions_for
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit, projects
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.projects import AccessChange, GoesOn, ProjectAccess

# Enough to recognise whom it is about.
NAMES = 50


async def _require(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> sa.Row[Any]:
    # First, and for every one of these: the table of members knows only its organisation,
    # so whoever names a project that they cannot see would find its members.
    await projects.require(session, project_id)
    row = await repo.get(session, project_id, user_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such member of this project.")
    return row


async def _given(session: AsyncSession, project_id: uuid.UUID, user_id: uuid.UUID) -> sa.Row[Any]:
    """Somebody who was added by hand. What a group gives is not here to change."""
    row = await _require(session, project_id, user_id)
    if row.given_role is None:
        raise PlimsollError(
            ErrorCode.CONFLICT,
            f"They are in this project by a group: {', '.join(row.group_names)}. Change what "
            "that group may do, or who is in it at your identity provider. To give this "
            "person more, add them by their address.",
        )
    return row


async def _record(
    session: AsyncSession,
    principal: AccessClaims,
    action: str,
    project_id: uuid.UUID,
    **metadata: Any,
) -> None:
    await audit.record(
        session,
        principal=principal,
        action=action,
        entity_type="project",
        entity_id=project_id,
        metadata=metadata,
    )


async def add(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID, email: str, role: str
) -> sa.Row[Any]:
    await projects.require(session, project_id)
    user_id = await repo.user_called(session, email)
    if user_id is None:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "Nobody in this organisation has that address. An administrator can add them "
            "under People, as a guest if they should see nothing else.",
        )
    if not await repo.add(
        session,
        org_id=principal.organization_id,
        project_id=project_id,
        user_id=user_id,
        role=role,
    ):
        raise PlimsollError(ErrorCode.CONFLICT, "They are a member of this project already.")
    await _record(
        session, principal, "project.member_added", project_id, userId=str(user_id), role=role
    )
    return await _require(session, project_id, user_id)


async def change(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
) -> sa.Row[Any]:
    before = await _given(session, project_id, user_id)
    if before.given_role != role:
        await repo.set_role(session, project_id, user_id, role)
        await _record(
            session,
            principal,
            "project.member_changed",
            project_id,
            userId=str(user_id),
            before=before.given_role,
            after=role,
        )
    return await _require(session, project_id, user_id)


async def remove(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """The last of its administrators as well: the organisation's can name another."""
    before = await _given(session, project_id, user_id)
    # Written first: whoever removes themselves from a closed project cannot see it after.
    await _record(
        session,
        principal,
        "project.member_removed",
        project_id,
        userId=str(user_id),
        role=before.given_role,
    )
    await repo.remove(session, project_id, user_id)


async def closing(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID
) -> AccessChange:
    """What closing it would do, for somebody to read before they do it."""
    project = await projects.require(session, project_id)
    # Somebody from outside is not told who works here, or what else there is.
    outsider = principal.role == GUEST
    many, names = await repo.without_membership(session, project_id, limit=NAMES)
    if project.access == CLOSED:
        many, names = 0, []
    stop = [
        row.name
        for row in await repo.schedules(session, project_id)
        if row.org_role != "ORG_ADMIN"
        and Permission.TEST_EXECUTE
        not in held_in_project(permissions_for(row.org_role), CLOSED, row.role)
    ]
    return AccessChange(
        access=project.access,
        loses=many,
        loses_names=[] if outsider else names,
        schedules_stop=stop,
        goes_on=[
            GoesOn(
                kind=row.kind,
                name=None
                if outsider and row.kind != "GITHUB"
                # An address can carry a secret after its host.
                else urlsplit(row.name).hostname
                if row.kind == "WEBHOOK"
                else row.name,
            )
            for row in await repo.goes_on(session, project_id)
        ],
        shared_secrets=[] if outsider else await repo.shared_secrets(session, project_id),
    )


async def set_access(
    session: AsyncSession, principal: AccessClaims, project_id: uuid.UUID, access: ProjectAccess
) -> Any:
    before = await projects.require(session, project_id)
    if before.access == access:
        return before
    row = await projects_repo.update(session, project_id, {"access": access})
    await _record(
        session,
        principal,
        "project.access_changed",
        project_id,
        before=before.access,
        after=access,
    )
    return row
