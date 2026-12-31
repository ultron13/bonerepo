"""Choosing a password, and being given one because the last is forgotten.

There is no mail with a link in it: an installation may have no mail server, and one that
has should not depend on it to be entered. Somebody else makes a temporary password and
passes it on, and it opens nothing until its owner has replaced it.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import users as repo
from plimsoll_api.repositories import users_admin
from plimsoll_api.security.passwords import hash_password, verify_password_async
from plimsoll_contracts.errors import ErrorCode

# Length is what makes one hard to guess. Rules about digits and capitals make people
# write "Password1!", so there are none.
SHORTEST = 12


class PasswordNotRight(Exception):
    """What was given as the current password is not it."""


def temporary() -> str:
    """Long enough that it does not need an expiry to be safe to hand over."""
    return secrets.token_urlsafe(24)


def _check(new: str, current: str, email: str) -> None:
    problem = None
    if len(new) < SHORTEST:
        problem = f"A password has at least {SHORTEST} characters."
    elif new == current:
        problem = "This is the password you have now. Choose another one."
    elif new.casefold() == email.casefold():
        problem = "Your email address is not a password."
    if problem is not None:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, problem)


async def choose(session: AsyncSession, user_id: uuid.UUID, *, current: str, new: str) -> None:
    """One's own. Every session there is ends with it: whoever changes a password because
    somebody else knows it means that one to be out."""
    held = await repo.credentials(session, user_id)
    if held is None or held.password_hash is None or held.provider_only:
        raise PlimsollError(
            ErrorCode.CONFLICT,
            "You sign in through your identity provider. Change your password there.",
        )
    if not await verify_password_async(held.password_hash, current):
        raise PasswordNotRight
    _check(new, current, held.email)
    hashed = await asyncio.to_thread(hash_password, new)
    if not await repo.set_password(session, user_id, hashed, instead_of=held.password_hash):
        # Changed by somebody else since it was read, a line ago.
        raise PasswordNotRight
    await users_admin.revoke_all_refresh_tokens(session, user_id)


async def replace(
    session: AsyncSession, user_id: uuid.UUID, *, beside_provider: bool = False
) -> tuple[sa.Row[Any], str]:
    """For somebody who does not know theirs. The old one stops working at once, and so does
    whatever is signed in with it."""
    row = await users_admin.get(session, user_id)
    held = await repo.credentials(session, user_id)
    if row is None or held is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such user in this organisation.")
    if row.status != "ACTIVE":
        raise PlimsollError(
            ErrorCode.CONFLICT, "They are deactivated. Reactivate them first, if they are back."
        )
    if held.provider_only and not beside_provider:
        raise PlimsollError(
            ErrorCode.CONFLICT,
            "They sign in through your identity provider. Their password is replaced there.",
        )
    password = temporary()
    hashed = await asyncio.to_thread(hash_password, password)
    await repo.set_password(session, user_id, hashed, is_temporary=True)
    await users_admin.revoke_all_refresh_tokens(session, user_id)
    return row, password
