"""Making a retried request the same request.

A pipeline step that times out and runs again must not start a second load
test against somebody's system.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def claim(
    session: AsyncSession, org_id: uuid.UUID, key: str, endpoint: str, request_hash: str
) -> bool:
    """Whether this caller is the first. A claim nobody completed lapses after
    ten minutes, so a crash does not make a key unusable."""
    row = (
        await session.execute(
            sa.text(
                "INSERT INTO idempotency_keys "
                "(organization_id, key, endpoint, request_hash, expires_at) "
                "VALUES (:org, :key, :endpoint, :hash, now() + INTERVAL '10 minutes') "
                "ON CONFLICT (organization_id, key) DO UPDATE SET "
                "  endpoint = EXCLUDED.endpoint, request_hash = EXCLUDED.request_hash, "
                "  status_code = NULL, response_body = NULL, created_at = now(), "
                "  expires_at = EXCLUDED.expires_at "
                "WHERE idempotency_keys.expires_at < now() RETURNING key"
            ),
            {"org": org_id, "key": key, "endpoint": endpoint, "hash": request_hash},
        )
    ).first()
    return row is not None


async def find(session: AsyncSession, key: str) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT endpoint, request_hash, status_code, response_body "
                "FROM idempotency_keys WHERE key = :key"
            ),
            {"key": key},
        )
    ).first()


async def complete(session: AsyncSession, key: str, status: int, body: dict[str, Any]) -> None:
    await session.execute(
        sa.text(
            "UPDATE idempotency_keys SET status_code = :status, "
            "  response_body = CAST(:body AS jsonb), expires_at = now() + INTERVAL '24 hours' "
            "WHERE key = :key"
        ),
        {"key": key, "status": status, "body": json.dumps(body)},
    )


async def release(session: AsyncSession, key: str) -> None:
    """The request was refused, so nothing happened that a retry could repeat."""
    await session.execute(
        sa.text("DELETE FROM idempotency_keys WHERE key = :key AND status_code IS NULL"),
        {"key": key},
    )
