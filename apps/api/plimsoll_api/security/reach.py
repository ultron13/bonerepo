"""Which projects somebody can see, from who they are."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.reach import EVERYTHING, NOTHING, Reach, guest, key, person
from plimsoll_api.db.session import session_for_org
from plimsoll_api.security.roles import GUEST, ROLE_PERMISSIONS
from plimsoll_api.security.tokens import AccessClaims


def reach_of(principal: AccessClaims) -> Reach:
    if principal.api_key_id is not None:
        # Made by an administrator. What it may do is in its scopes.
        return key(principal.api_key_id) if principal.for_projects else EVERYTHING
    if principal.role == "ORG_ADMIN":
        return EVERYTHING
    if principal.user_id is None or principal.role not in ROLE_PERMISSIONS:
        return NOTHING
    if principal.role == GUEST:
        return guest(principal.user_id)
    return person(principal.user_id)


def session_for(principal: AccessClaims) -> AbstractAsyncContextManager[AsyncSession]:
    """One transaction, that sees what this principal may see."""
    return session_for_org(principal.organization_id, reach_of(principal))
