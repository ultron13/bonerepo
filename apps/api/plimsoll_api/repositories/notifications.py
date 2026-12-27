"""Channels, and what is on its way to them."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, organization_id, project_id, name, kind, tell, shown, target_ciphertext, "
    "target_key_ref, last_sent_at, last_error, created_at"
)


async def insert(session: AsyncSession, **values: Any) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO notification_channels (id, organization_id, project_id, name, kind, "  # noqa: S608
                "  tell, shown, target_ciphertext, target_key_ref, created_by, last_sent_at) "
                "VALUES (:id, :organization_id, :project_id, :name, :kind, :tell, :shown, "
                "  :target_ciphertext, :target_key_ref, :created_by, now()) "
                f"RETURNING {_COLUMNS}"
            ),
            values,
        )
    ).one()


async def get(session: AsyncSession, channel_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(f"SELECT {_COLUMNS} FROM notification_channels WHERE id = :id"),  # noqa: S608
            {"id": channel_id},
        )
    ).first()


async def list_all(session: AsyncSession) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(f"SELECT {_COLUMNS} FROM notification_channels ORDER BY name")  # noqa: S608
            )
        ).all()
    )


async def delete(session: AsyncSession, channel_id: uuid.UUID) -> bool:
    row = (
        await session.execute(
            sa.text("DELETE FROM notification_channels WHERE id = :id RETURNING id"),
            {"id": channel_id},
        )
    ).first()
    return row is not None


async def record(session: AsyncSession, channel_id: uuid.UUID, error: str | None) -> None:
    await session.execute(
        sa.text(
            "UPDATE notification_channels SET last_error = :error, "
            "  last_sent_at = CASE WHEN CAST(:error AS text) IS NULL THEN now() "
            "                 ELSE last_sent_at END WHERE id = :id"
        ),
        {"id": channel_id, "error": error},
    )


async def finish(session: AsyncSession, channel_id: uuid.UUID, run_id: uuid.UUID) -> None:
    await session.execute(
        sa.text(
            "UPDATE notifications SET finished = TRUE WHERE channel_id = :channel AND run_id = :run"
        ),
        {"channel": channel_id, "run": run_id},
    )


async def claim(session: AsyncSession, *, limit: int, attempts: int) -> list[sa.Row[Any]]:
    """Across every organisation, through a function that returns names and no more."""
    return list(
        (
            await session.execute(
                sa.text("SELECT * FROM maintenance_claim_notifications(:limit, :attempts)"),
                {"limit": limit, "attempts": attempts},
            )
        ).all()
    )


async def run_with_names(session: AsyncSession, run_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT r.id, r.run_number, r.status, r.summary, r.sla_result, r.degraded, "
                "       COALESCE((r.configuration_snapshot->>'check')::bool, false) AS is_check, "
                "       t.name AS test_name, p.name AS project_name "
                "FROM test_runs r JOIN performance_tests t ON t.id = r.performance_test_id "
                "JOIN projects p ON p.id = r.project_id WHERE r.id = :id"
            ),
            {"id": run_id},
        )
    ).first()
