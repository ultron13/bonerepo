"""Inviting people, changing what they may do, and removing them."""

from __future__ import annotations

import secrets
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import organizations, user_identities
from plimsoll_api.repositories import users_admin as repo
from plimsoll_api.security.passwords import hash_password
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.users import UserInvite

ACTIVE = "ACTIVE"
SUSPENDED = "SUSPENDED"
ADDRESS_NOT_FREE = (
    "This address cannot be invited. If the person is not in the list of people already, "
    "use another address of theirs."
)


def _temporary_password() -> str:
    """Long enough that it does not need an expiry to be safe to hand over."""
    return secrets.token_urlsafe(24)


async def invite(
    session: AsyncSession, org_id: uuid.UUID, body: UserInvite
) -> tuple[sa.Row[Any], str]:
    password = _temporary_password()
    try:
        row = await repo.insert(
            session,
            user_id=uuid.uuid4(),
            org_id=org_id,
            email=str(body.email),
            name=body.name,
            org_role=body.org_role,
            password_hash=hash_password(password),
        )
    except IntegrityError as exc:
        # 23505 is unique_violation: the address has an account, here or in another
        # organisation. Which of the two is not said, and neither is that there is one
        # elsewhere: it is another customer's business who works for them.
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise PlimsollError(
                ErrorCode.CONFLICT,
                ADDRESS_NOT_FREE,
            ) from exc
        raise
    return row, password


async def change_role(
    session: AsyncSession, user_id: uuid.UUID, org_role: str | None
) -> sa.Row[Any]:
    """What a person gives by hand. A group of theirs may give more, and the highest counts.
    With none, nobody gave them anything: they are what everybody is who signs in.

    Demoting the last administrator is refused for the same reason deactivating them is:
    it would leave the organisation unadministrable."""
    await repo.one_at_a_time(session)
    current = await repo.get(session, user_id)
    if current is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such user in this organisation.")
    # What is refused is taken back with it.
    async with session.begin_nested():
        row = await repo.set_role(
            session,
            user_id,
            org_role or await organizations.sign_in_role(session),
            by_hand=org_role is not None,
        )
        assert row is not None  # The row was read a moment ago inside this transaction.
        if (
            current.org_role == "ORG_ADMIN"
            and row.org_role != "ORG_ADMIN"
            and await repo.count_active_admins(session, excluding=user_id) == 0
        ):
            raise PlimsollError(
                ErrorCode.VALIDATION_FAILED,
                "This is the last active administrator. Promote somebody else first.",
            )
    return row


async def deactivate(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any]:
    await repo.one_at_a_time(session)
    current = await repo.get(session, user_id)
    if current is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such user in this organisation.")
    if (
        current.org_role == "ORG_ADMIN"
        and await repo.count_active_admins(session, excluding=user_id) == 0
    ):
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "This is the last active administrator. Promote somebody else first.",
        )
    row = await repo.set_status(session, user_id, SUSPENDED)
    # The status blocks a new sign-in; this ends the sessions that already
    # exist. Both are needed, and the second is the one that is easy to miss.
    await repo.revoke_all_refresh_tokens(session, user_id)
    assert row is not None
    return row


async def reactivate(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any]:
    row = await repo.set_status(session, user_id, ACTIVE)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such user in this organisation.")
    return row


async def same_person(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any]:
    """Whoever came with their address and another id at the provider is them, made anew
    there. That id counts from now on, and the one before no longer does."""
    if await repo.get(session, user_id) is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such user in this organisation.")
    try:
        taken = await user_identities.take_other(session, user_id)
    except IntegrityError as exc:
        raise PlimsollError(
            ErrorCode.CONFLICT, "Whoever came has an account of their own by now."
        ) from exc
    if not taken:
        raise PlimsollError(ErrorCode.CONFLICT, "Nobody else came with this person's address.")
    row = await repo.get(session, user_id)
    assert row is not None
    return row


async def somebody_new(session: AsyncSession, user_id: uuid.UUID) -> sa.Row[Any]:
    """The address is somebody else's now. This account ends and lets go of it, and whoever
    has it gets one of their own when they next sign in."""
    row = await deactivate(session, user_id)
    await user_identities.drop_other(session, user_id)
    local, _, domain = str(row.email).rpartition("@")
    # Not one that can be written to. What it was stays readable, for the audit log's sake.
    freed = f"former-{user_id.hex[:8]}-{local}"[:200] + f"@{domain}"
    if not await repo.set_email(session, user_id, freed):
        raise PlimsollError(ErrorCode.CONFLICT, "This was done for this person before.")
    released = await repo.get(session, user_id)
    assert released is not None
    return released
