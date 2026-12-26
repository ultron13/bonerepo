"""Webhook subscriptions, organisation-scoped by row-level security."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "s.id, s.url, s.events, s.status, s.created_at, s.failing_since, s.last_error, "
    "s.last_sent_at, "
    "(SELECT count(*) FROM webhook_deliveries d WHERE d.webhook_id = s.id) AS waiting"
)


async def list_for_org(session: AsyncSession) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM webhook_subscriptions s "  # noqa: S608
                    "ORDER BY created_at DESC, id DESC"
                )
            )
        ).all()
    )


async def insert(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    url: str,
    events: list[str],
    ciphertext: bytes,
    key_ref: str,
    created_by: uuid.UUID | None,
) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO webhook_subscriptions AS s "  # noqa: S608
                "(id, organization_id, url, events, secret_ciphertext, key_ref, "
                " status, created_by) "
                "VALUES (:id, :org, :url, :events, :ciphertext, :key_ref, 'ACTIVE', :by) "
                f"RETURNING {_COLUMNS}"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "url": url,
                "events": events,
                "ciphertext": ciphertext,
                "key_ref": key_ref,
                "by": created_by,
            },
        )
    ).one()


async def delete(session: AsyncSession, webhook_id: uuid.UUID) -> bool:
    result = await session.execute(
        sa.text("DELETE FROM webhook_subscriptions WHERE id = :id RETURNING id"),
        {"id": webhook_id},
    )
    return result.first() is not None


async def enqueue(session: AsyncSession, *, org_id: uuid.UUID, event: str, body: str) -> None:
    """One row for each active subscription that asked for this event.

    A family is the part before the first dot. Audit events arrive already
    prefixed -- `audit.user.deactivated` -- so `audit.*` is every action in
    the trail, which is what a SIEM wants rather than a chosen part of it.
    """
    await session.execute(
        sa.text(
            "INSERT INTO webhook_deliveries (organization_id, webhook_id, body) "
            "SELECT :org, id, :body FROM webhook_subscriptions "
            "WHERE organization_id = :org AND status = 'ACTIVE' "
            "  AND (:event = ANY(events) OR :family = ANY(events))"
        ),
        {"org": org_id, "event": event, "family": event.split(".")[0] + ".*", "body": body},
    )


async def claim(session: AsyncSession, *, limit: int, hold_seconds: int) -> list[sa.Row[Any]]:
    """Across every organisation, through a function that returns names and no more."""
    return list(
        (
            await session.execute(
                sa.text("SELECT * FROM maintenance_claim_webhooks(:limit, :hold)"),
                {"limit": limit, "hold": hold_seconds},
            )
        ).all()
    )


async def receiver(session: AsyncSession, webhook_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT id, url, secret_ciphertext, key_ref, failing_since "
                "FROM webhook_subscriptions WHERE id = :id AND status = 'ACTIVE'"
            ),
            {"id": webhook_id},
        )
    ).first()


async def waiting(session: AsyncSession, webhook_id: uuid.UUID, *, limit: int) -> list[sa.Row[Any]]:
    """Oldest first."""
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT id, body FROM webhook_deliveries WHERE webhook_id = :id "
                    "ORDER BY seq LIMIT :limit"
                ),
                {"id": webhook_id, "limit": limit},
            )
        ).all()
    )


async def done(session: AsyncSession, webhook_id: uuid.UUID, delivery_id: uuid.UUID) -> None:
    """It has it, or has said that it does not want it."""
    await session.execute(
        sa.text("DELETE FROM webhook_deliveries WHERE id = :id AND webhook_id = :webhook"),
        {"id": delivery_id, "webhook": webhook_id},
    )


async def answered(session: AsyncSession, webhook_id: uuid.UUID, error: str | None) -> None:
    """It is there. An error now is what it did not want."""
    await session.execute(
        sa.text(
            "UPDATE webhook_subscriptions SET not_before = NULL, failing_since = NULL, "
            "  last_error = :error, last_sent_at = now() WHERE id = :id"
        ),
        {"id": webhook_id, "error": error},
    )


async def try_later(
    session: AsyncSession, webhook_id: uuid.UUID, *, seconds: float, error: str
) -> None:
    await session.execute(
        sa.text(
            "UPDATE webhook_subscriptions "
            "SET not_before = now() + CAST(:seconds AS double precision) * INTERVAL '1 second', "
            "  failing_since = COALESCE(failing_since, now()), last_error = :error "
            "WHERE id = :id"
        ),
        {"id": webhook_id, "seconds": seconds, "error": error},
    )


async def resume(session: AsyncSession, webhook_id: uuid.UUID) -> sa.Row[Any] | None:
    """Also asks at once, for one that is only being waited for."""
    return (
        await session.execute(
            sa.text(
                "UPDATE webhook_subscriptions AS s "  # noqa: S608
                "SET status = 'ACTIVE', not_before = NULL, failing_since = NULL, "
                "  last_error = NULL, updated_at = now() "
                f"WHERE id = :id RETURNING {_COLUMNS}"
            ),
            {"id": webhook_id},
        )
    ).first()


async def suspend(session: AsyncSession, webhook_id: uuid.UUID, reason: str) -> None:
    """Stopped, and what waited for it is let go: nobody is coming for it."""
    await session.execute(
        sa.text(
            "UPDATE webhook_subscriptions "
            "SET status = 'SUSPENDED', last_error = :reason, updated_at = now() WHERE id = :id"
        ),
        {"id": webhook_id, "reason": reason},
    )
    await session.execute(
        sa.text("DELETE FROM webhook_deliveries WHERE webhook_id = :id"), {"id": webhook_id}
    )
