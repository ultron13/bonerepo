"""The groups in somebody's own last sign-in, so that whoever gives a group a role can copy
how the provider writes it. All of them, and so not in the database: for an hour, and shown
to that person alone."""

from __future__ import annotations

import json
import logging
import uuid

from redis.exceptions import RedisError

from plimsoll_api.messaging import get_bus

KEPT_SECONDS = 3600
# More than anybody reads through, and no more than a provider sends.
MOST = 500

logger = logging.getLogger(__name__)


def _key(org_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return f"oidc:groups:{org_id}:{user_id}"


async def keep(org_id: uuid.UUID, user_id: uuid.UUID, groups: list[str] | None) -> None:
    """`None` is a provider that left them out."""
    said = None if groups is None else sorted(set(groups))[:MOST]
    try:
        await get_bus().client.set(_key(org_id, user_id), json.dumps(said), ex=KEPT_SECONDS)
    except RedisError:
        # A help for one page. Nobody is kept from signing in by it.
        logger.warning("the groups of a sign-in could not be kept for its person")


async def of(org_id: uuid.UUID, user_id: uuid.UUID) -> tuple[list[str] | None, bool]:
    """What there is, and whether the provider left them out."""
    raw = await get_bus().client.get(_key(org_id, user_id))
    if raw is None:
        return None, False
    said = json.loads(raw)
    return said, said is None
