from __future__ import annotations

import secrets
from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.config import get_settings
from plimsoll_api.db.session import bind_session_to_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import organizations
from plimsoll_api.repositories import users as user_repo
from plimsoll_api.security.passwords import hash_password, verify_password_async
from plimsoll_api.security.throttle import NOBODY, Throttled, record_success
from plimsoll_api.security.tokens import issue_access_token
from plimsoll_api.services import audit, passwords
from plimsoll_api.services.refresh import issue_family
from plimsoll_contracts.errors import ErrorCode

# A real hash of a value nobody knows. Verifying against it when the account
# does not exist costs the same as a genuine mismatch, so response time does
# not reveal which addresses are registered.
_DUMMY_HASH = hash_password(secrets.token_urlsafe(32))
# Held against a password each time, whatever there is. An address in two organisations took
# twice as long as others, and that told a stranger so.
CHECKS = 2


class AuthenticationFailed(Exception):
    """Credentials did not match, or the account is not active."""

    def __init__(self, tried: Collection[object], *, some_closed: bool = False) -> None:
        super().__init__("Email or password is incorrect.")
        # It may be right for one that was not looked at. "Incorrect" could be a lie.
        self.some_closed = some_closed
        # What it was held against, and so what the failure counts for.
        self.tried = tried


class PasswordIsTemporary(Exception):
    """They matched, and somebody else chose the password. It opens nothing by itself."""


class ProviderDecides(Exception):
    """They matched, and this person is known at the organisation's identity provider, which
    says whether they may still come in and which groups they are in. A password says neither."""

    def __init__(self, slug: str) -> None:
        super().__init__("You sign in through your organisation's identity provider.")
        self.slug = slug


class WhichOrganisation(Exception):
    """This address and this password are somebody's in more than one."""

    def __init__(self, among: list[sa.Row[Any]]) -> None:
        super().__init__("You have an account in more than one organisation. Choose which.")
        self.among = [
            {"slug": row.organization_slug, "name": row.organization_name} for row in among
        ]


async def _account(
    session: AsyncSession,
    email: str,
    password: str,
    organization: str | None,
    closed: frozenset[str],
) -> sa.Row[Any]:
    """Whose password it is, of all who have the address.

    Another organisation may have invited it, and that is no reason to keep somebody out of
    their own. So the password says which of them it is, and nobody is told that there are
    others who does not know theirs too.
    """
    accounts = [
        row
        for row in await user_repo.accounts_of(session, email)
        if row.password_hash is not None
        and row.status == "ACTIVE"
        and organization in (None, row.organization_slug)
    ]
    # Guessed at too often. Another account with the same address is not closed by that, nor
    # does signing in to that one open this one again.
    tried = [row for row in accounts if str(row.id) not in closed]
    if not tried and (accounts or NOBODY in closed):
        raise Throttled
    theirs = [row for row in tried if await verify_password_async(row.password_hash, password)]
    for _ in range(CHECKS - len(tried)):
        await verify_password_async(_DUMMY_HASH, password)
    if not theirs:
        raise AuthenticationFailed(
            [row.id for row in tried], some_closed=len(tried) < len(accounts)
        )
    await record_success(email, [row.id for row in theirs])
    if len(theirs) > 1:
        raise WhichOrganisation(theirs)
    return theirs[0]


async def authenticate(
    session: AsyncSession,
    email: str,
    password: str,
    address: str,
    new_password: str | None = None,
    organization: str | None = None,
    closed: frozenset[str] = frozenset(),
) -> tuple[str, str, int]:
    """Returns (access_token, refresh_token, access_ttl_seconds).

    The session arrives unscoped, because no organisation is known until the
    user is resolved. It is bound to the principal's organisation before the
    refresh-token family is written, which is what lets that write pass the
    tenant policy.

    A temporary password is taken only together with the one that replaces it.
    `closed` are the accounts that were guessed at too often.
    """
    row = await _account(session, email, password, organization, closed)
    await bind_session_to_org(session, row.organization_id)

    held = await user_repo.credentials(session, row.id)
    assert held is not None
    if held.provider_only:
        raise ProviderDecides(await organizations.slug(session))
    if held.password_temporary and new_password is None:
        raise PasswordIsTemporary
    if new_password is not None:
        if not held.password_temporary:
            raise PlimsollError(
                ErrorCode.VALIDATION_FAILED,
                "This password is your own already. Sign in with it, and change it there.",
            )
        try:
            await passwords.choose(session, row.id, current=password, new=new_password)
        except passwords.PasswordNotRight as exc:
            raise AuthenticationFailed([row.id]) from exc
        await audit.record_for_user(
            session,
            org_id=row.organization_id,
            user_id=row.id,
            action="auth.password_changed",
            entity_type="user",
            entity_id=row.id,
            address=address,
        )

    # Only now: a group's role is behind the organisation's policy.
    profile = await user_repo.get_profile(session, row.id)
    assert profile is not None
    access = issue_access_token(row.id, row.organization_id, profile.org_role)
    refresh = await issue_family(session, row.id, row.organization_id)
    await audit.record_for_user(
        session,
        org_id=row.organization_id,
        user_id=row.id,
        action="auth.signed_in",
        entity_type="user",
        entity_id=row.id,
        address=address,
    )
    return access, refresh, get_settings().access_token_ttl_seconds
