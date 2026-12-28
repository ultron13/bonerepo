"""What a principal may do, checked server-side on every route."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.dependencies import CurrentPrincipal
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import members
from plimsoll_api.security.reach import session_for
from plimsoll_api.security.roles import (
    GUEST,
    PROJECT_ROLE_PERMISSIONS,
    READ_PERMISSIONS,
    ROLE_PERMISSIONS,
    Permission,
    held_by,
    held_everywhere,
    held_in_project,
    permissions_for,
)
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_contracts.errors import ErrorCode

__all__ = [
    "ANY_PROJECT",
    "READ_PERMISSIONS",
    "ROLE_PERMISSIONS",
    "WHAT_THEY_SEE",
    "Permission",
    "held_by",
    "permissions_for",
    "permissions_in",
    "requires",
]

# In the organisation, or in at least one project. The route asks for each thing it touches.
ANY_PROJECT = "any project"
# A list that holds what the caller can see, and nothing for a guest of no project.
WHAT_THEY_SEE = "what they see"

NOT_THERE = {
    "project_id": "No such project.",
    "test_id": "No such performance test.",
    "run_id": "No such run.",
    "schedule_id": "No such schedule.",
    "repo_id": "No such script repository.",
    "version_id": "No such script version.",
}


async def permissions_in(
    session: AsyncSession, principal: AccessClaims, of: str, entity_id: uuid.UUID
) -> frozenset[Permission] | None:
    """What they may do in the project of this. Nothing at all if it is not there for
    them, which is not the same as being there with no right to touch it."""
    found = await members.standing(session, of, entity_id, principal.user_id)
    if found is None:
        return None
    if held_everywhere(principal):
        return held_by(principal)
    return held_in_project(held_by(principal), found.access, found.role)


def requires(permission: Permission, *, of: str | None = None) -> Callable[..., Awaitable[None]]:
    """`of` is the part of the address that says in which project, or one of the two
    constants above. Without it, the permission is for the whole organisation. A test
    reads this from every route, and fails for one that should say where and does not."""
    assert of is None or of in (*NOT_THERE, ANY_PROJECT, WHAT_THEY_SEE), of

    async def guard(principal: CurrentPrincipal, request: Request) -> None:
        if of is None or (held_everywhere(principal) and not principal.for_projects):
            allowed = permission in held_by(principal)
        elif of == WHAT_THEY_SEE:
            allowed = principal.role == GUEST or permission in held_by(principal)
        elif of == ANY_PROJECT:
            allowed = permission in held_by(principal)
            if not allowed and principal.user_id is not None:
                async with session_for(principal) as session:
                    roles = await members.roles_of(session, principal.user_id)
                allowed = any(
                    permission in PROJECT_ROLE_PERMISSIONS.get(role, ()) for role in roles.values()
                )
        else:
            try:
                entity_id = uuid.UUID(request.path_params[of])
            except ValueError as exc:
                raise PlimsollError(ErrorCode.NOT_FOUND, NOT_THERE[of]) from exc
            # A transaction of its own: some routes must hold none while they talk to Git.
            async with session_for(principal) as session:
                held = await permissions_in(session, principal, of, entity_id)
            if held is None:
                raise PlimsollError(ErrorCode.NOT_FOUND, NOT_THERE[of])
            allowed = permission in held
        if not allowed:
            raise PlimsollError(
                ErrorCode.PERMISSION_DENIED,
                f"This action requires the {permission} permission.",
            )

    guard.asks = (permission, of)  # type: ignore[attr-defined]
    return guard
