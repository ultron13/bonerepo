"""Events for the receivers an organisation named: written here, sent by the worker."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import webhooks as repo


async def queue(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    event: str,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
    api_key_id: uuid.UUID | None = None,
    address: str | None = None,
    occurred_at: str | None = None,
) -> None:
    """In the caller's transaction: what is rolled back was never announced, and what
    is committed cannot be forgotten."""
    body = json.dumps(
        {
            # The same for every receiver and every attempt, so that one that gets
            # it twice can tell.
            "id": str(uuid.uuid4()),
            "event": event,
            "occurredAt": occurred_at or datetime.now(UTC).isoformat(),
            "organizationId": str(org_id),
            "entity": {"type": entity_type, "id": str(entity_id) if entity_id else None},
            "actorId": str(user_id) if user_id else None,
            "apiKeyId": str(api_key_id) if api_key_id else None,
            "address": address,
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    await repo.enqueue(session, org_id=org_id, event=event, body=body)
