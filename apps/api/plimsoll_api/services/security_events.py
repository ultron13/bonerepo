"""What somebody tried and was refused: counted, and in the audit trail of whoever it
was tried on.

These are written after the answer, apart from it. A refused request is rolled back and
would take its record with it. And a sign-in that is refused has to take as long for an
account that exists as for one that does not, or the difference says which do.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Coroutine
from typing import Any

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.messaging import get_bus
from plimsoll_api.repositories import users as users_repo
from plimsoll_api.security.reach import session_for
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit

logger = logging.getLogger(__name__)

# Held, or the loop may drop a task that nothing refers to.
_writing: set[asyncio.Task[None]] = set()
# Somebody guessing must not be able to fill the database, or the memory, with it.
MOST_AT_ONCE = 200


def later(work: Coroutine[Any, Any, None]) -> None:
    if len(_writing) >= MOST_AT_ONCE:
        work.close()
        logger.warning("a refusal was counted and not recorded: too many are being written")
        return

    async def guarded() -> None:
        try:
            await work
        except Exception:
            logger.exception("a refusal could not be recorded")

    task = asyncio.create_task(guarded())
    _writing.add(task)
    task.add_done_callback(_writing.discard)


async def finish() -> None:
    """On the way out."""
    if _writing:
        await asyncio.wait(_writing, timeout=5)


async def sign_in_refused(
    email: str, address: str, action: str, organization: str | None = None
) -> None:
    """Nothing, when there is no such account: there is nobody whose trail it is in,
    and the address typed may be a password in the wrong box.

    An address may have accounts in several organisations. Each is told that it was tried,
    and none from where: it may be the other's own person, who mistyped, and any organisation
    can invite any address. Whoever runs the deployment has it in the log.
    """
    async with session_for_org(None, NOTHING) as session:
        accounts = [
            account
            for account in await users_repo.accounts_of(session, email)
            # Named, and then it was tried on no other.
            if organization in (None, account.organization_slug)
        ]
    if len(accounts) > 1:
        logger.info(
            "%s from %s, on the accounts %s",
            action,
            address,
            ", ".join(str(account.id) for account in accounts),
        )
    for account in accounts:
        await _refused(
            account.organization_id,
            action,
            address if len(accounts) == 1 else None,
            user_id=account.id,
        )


async def sign_in_throttled(email: str, address: str, organization: str | None = None) -> None:
    """Once for each time the throttle closes, not for every knock on it."""
    asked = f"{email.strip().lower()}\n{address}\n{organization or ''}"
    digest = hashlib.sha256(asked.encode()).hexdigest()[:32]
    first = await get_bus().client.set(
        f"auth:fail:told:{digest}", "1", nx=True, ex=get_settings().auth_failure_window_seconds
    )
    if first:
        await sign_in_refused(email, address, "auth.sign_in_throttled", organization)


async def sso_refused(org_id: uuid.UUID, address: str) -> None:
    await _refused(org_id, "auth.sso_refused", address)


async def _refused(
    org_id: uuid.UUID, action: str, address: str | None, *, user_id: uuid.UUID | None = None
) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        # The account is what it was done to. Who did it is the question.
        await audit.record_unattributed(
            session,
            org_id=org_id,
            action=action,
            entity_type="user" if user_id else None,
            entity_id=user_id,
            address=address,
        )


async def caller_refused(
    principal: AccessClaims,
    action: str,
    *,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    async with session_for(principal) as session:
        await audit.record(
            session,
            principal=principal,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            metadata=metadata,
        )
