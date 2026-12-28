from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.session import whole_organization

_SELECT = (
    "SELECT s.id, s.performance_test_id, s.cron, s.run_at, s.timezone, s.enabled, s.runs_as, "
    "  s.next_run_at, s.last_run_id, s.last_error, s.last_error_at, s.created_at, "
    "  u.email AS runs_as_email, t.name AS test_name, t.project_id "
    "FROM schedules s JOIN users u ON u.id = s.runs_as "
    "JOIN performance_tests t ON t.id = s.performance_test_id "
)


async def insert(session: AsyncSession, **values: Any) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO schedules (id, organization_id, performance_test_id, cron, run_at, "
            "  timezone, runs_as, next_run_at) "
            "VALUES (:id, :organization_id, :test_id, :cron, :run_at, :timezone, :runs_as, "
            "  :next_run_at)"
        ),
        values,
    )


async def get(session: AsyncSession, schedule_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(sa.text(_SELECT + "WHERE s.id = :id"), {"id": schedule_id})
    ).first()


async def for_test(session: AsyncSession, test_id: uuid.UUID) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    _SELECT + "WHERE s.performance_test_id = :test ORDER BY s.created_at, s.id"
                ),
                {"test": test_id},
            )
        ).all()
    )


async def count(session: AsyncSession) -> int:
    async with whole_organization(session):
        return int(await session.scalar(sa.text("SELECT count(*) FROM schedules")) or 0)


async def delete(session: AsyncSession, schedule_id: uuid.UUID) -> None:
    await session.execute(sa.text("DELETE FROM schedules WHERE id = :id"), {"id": schedule_id})


async def switch(
    session: AsyncSession,
    schedule_id: uuid.UUID,
    *,
    enabled: bool,
    next_run_at: datetime | None,
    runs_as: uuid.UUID | None = None,
    error: str | None = None,
) -> None:
    """On, and then as whoever turned it on; or off, and why if nobody asked for that."""
    await session.execute(
        sa.text(
            "UPDATE schedules SET enabled = :enabled, next_run_at = :next, not_before = NULL, "
            "  runs_as = COALESCE(CAST(:runs_as AS uuid), runs_as), last_error = :error, "
            "  last_error_at = CASE WHEN CAST(:error AS text) IS NULL THEN NULL ELSE now() END "
            "WHERE id = :id"
        ),
        {
            "id": schedule_id,
            "enabled": enabled,
            "next": next_run_at,
            "runs_as": runs_as,
            "error": error,
        },
    )


async def claim(session: AsyncSession, *, limit: int) -> list[sa.Row[Any]]:
    """Across every organisation, through a function that returns names and no more."""
    return list(
        (
            await session.execute(
                sa.text("SELECT * FROM maintenance_claim_schedules(:limit)"), {"limit": limit}
            )
        ).all()
    )


async def move_on(
    session: AsyncSession,
    schedule_id: uuid.UUID,
    *,
    due: datetime,
    next_run_at: datetime | None,
    run_id: uuid.UUID | None,
    error: str | None,
) -> bool:
    """Done with this one, started or not. False when somebody else was first."""
    row = (
        await session.execute(
            sa.text(
                "UPDATE schedules SET next_run_at = :next, not_before = NULL, "
                "  last_run_id = COALESCE(CAST(:run AS uuid), last_run_id), last_error = :error, "
                "  last_error_at = CASE WHEN CAST(:error AS text) IS NULL THEN NULL ELSE now() END "
                "WHERE id = :id AND next_run_at = :due RETURNING id"
            ),
            {"id": schedule_id, "due": due, "next": next_run_at, "run": run_id, "error": error},
        )
    ).first()
    return row is not None


async def try_later(
    session: AsyncSession, schedule_id: uuid.UUID, *, due: datetime, seconds: int, error: str
) -> None:
    await session.execute(
        sa.text(
            "UPDATE schedules SET not_before = now() + :seconds * INTERVAL '1 second', "
            "  last_error = :error, last_error_at = now() WHERE id = :id AND next_run_at = :due"
        ),
        {"id": schedule_id, "due": due, "seconds": seconds, "error": error},
    )


async def run_for(session: AsyncSession, schedule_id: uuid.UUID, due: datetime) -> uuid.UUID | None:
    found: uuid.UUID | None = await session.scalar(
        sa.text("SELECT id FROM test_runs WHERE schedule_id = :id AND scheduled_for = :due"),
        {"id": schedule_id, "due": due},
    )
    return found


async def still_running(session: AsyncSession, schedule_id: uuid.UUID) -> int | None:
    number: int | None = await session.scalar(
        sa.text(
            "SELECT run_number FROM test_runs WHERE schedule_id = :id "
            "AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED') LIMIT 1"
        ),
        {"id": schedule_id},
    )
    return number
