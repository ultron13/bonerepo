from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.config import get_settings
from plimsoll_api.repositories import refresh_tokens as repo


class RefreshRejected(Exception):
    """The token was unknown, already consumed, revoked, or expired."""

    # One that was good once and has been used: somebody has a copy.
    replayed = False
    # Whose session that was.
    user_id: uuid.UUID | None = None


class ConfirmAgain(RefreshRejected):
    """The session is good, and the provider has to say again who this is."""

    def __init__(self, slug: str) -> None:
        super().__init__("Your identity provider has to confirm again who you are.")
        self.slug = slug


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


async def organization_for(session: AsyncSession, raw_token: str) -> uuid.UUID | None:
    """The organisation a presented token belongs to, live or already consumed.

    A consumed token still resolves, because rotating one is the theft signal
    and revoking its family needs the family to be reachable.
    """
    return await repo.organization_for_token(session, _hash(raw_token))


async def issue_family(
    session: AsyncSession, user_id: uuid.UUID, org_id: uuid.UUID, *, by_sign_on: bool = False
) -> str:
    raw = secrets.token_urlsafe(48)
    family_id = uuid.uuid4()
    expires_at = datetime.now(UTC) + timedelta(seconds=get_settings().refresh_token_ttl_seconds)
    await repo.insert_family(
        session, family_id, org_id, user_id, _hash(raw), expires_at, by_sign_on
    )
    await repo.record_history(session, family_id, org_id, _hash(raw))
    return raw


async def revoke(session: AsyncSession, raw_token: str) -> uuid.UUID | None:
    """Kill the whole family a token belongs to, live or already consumed. Whose it
    was, or nothing if it had ended already."""
    return await repo.revoke_family_containing(session, _hash(raw_token))


async def _confirmed_until(session: AsyncSession, family_id: uuid.UUID) -> datetime | None:
    """Worked out each time, so that a change to how long counts for sessions that are open."""
    row = await repo.confirmed_until(session, family_id)
    if row.until is not None and row.until <= datetime.now(UTC):
        if row.slug is None:
            raise RefreshRejected("Refresh token expired.")
        raise ConfirmAgain(row.slug)
    until: datetime | None = row.until
    return until


async def rotate(
    session: AsyncSession, raw_token: str
) -> tuple[str | None, uuid.UUID, uuid.UUID, datetime | None]:
    """Returns the new token, or None when the caller already holds it: another
    tab rotated this one a moment ago, and the browser has that cookie. Last, when the
    provider has to be asked again, if it has to.

    On RefreshRejected the caller must still commit. A replay revokes the family,
    and a rollback would undo that at the one moment it matters.
    """
    token_hash = _hash(raw_token)
    row = await repo.find_by_hash(session, token_hash)

    if row is None:
        sibling = await repo.replaced_just_now(
            session, token_hash, get_settings().refresh_reuse_grace_seconds
        )
        if sibling is not None and sibling.expires_at > datetime.now(UTC):
            until = await _confirmed_until(session, sibling.id)
            return None, sibling.user_id, sibling.organization_id, until
        # Not the live token. If we have ever seen it, it is a replay: kill the family.
        ended = await repo.revoke_family_containing(session, token_hash)
        rejected = RefreshRejected("Unknown or already-consumed refresh token.")
        rejected.replayed, rejected.user_id = ended is not None, ended
        raise rejected

    if row.revoked_at is not None:
        raise RefreshRejected("This token family has been revoked.")
    if row.expires_at <= datetime.now(UTC):
        raise RefreshRejected("Refresh token expired.")
    # Before it is used up: the token stays as it is, and says the same when asked again.
    until = await _confirmed_until(session, row.id)

    new_raw = secrets.token_urlsafe(48)
    await repo.replace_hash(session, row.id, _hash(new_raw))
    await repo.record_history(session, row.id, row.organization_id, _hash(new_raw))
    return new_raw, row.user_id, row.organization_id, until
