"""Result destinations, and how far each run has got towards them."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

COLUMNS = (
    "id, name, kind, url, token_ciphertext, token_key_ref, last_sent_at, last_error, created_at"
)


async def list_all(session: AsyncSession) -> list[sa.Row[Any]]:
    query = sa.text(f"SELECT {COLUMNS} FROM result_destinations ORDER BY name")  # noqa: S608
    return list((await session.execute(query)).all())


async def get(session: AsyncSession, destination_id: uuid.UUID) -> sa.Row[Any] | None:
    query = sa.text(f"SELECT {COLUMNS} FROM result_destinations WHERE id = :id")  # noqa: S608
    return (await session.execute(query, {"id": destination_id})).first()


async def insert(session: AsyncSession, **values: Any) -> sa.Row[Any]:
    query = sa.text(
        "INSERT INTO result_destinations (id, organization_id, name, kind, url, "  # noqa: S608
        " token_ciphertext, token_key_ref, created_by) "
        "VALUES (:id, :organization_id, :name, :kind, :url, "
        f" :token_ciphertext, :token_key_ref, :created_by) RETURNING {COLUMNS}"
    )
    return (await session.execute(query, values)).one()


async def delete(session: AsyncSession, destination_id: uuid.UUID) -> bool:
    gone = await session.execute(
        sa.text("DELETE FROM result_destinations WHERE id = :id RETURNING id"),
        {"id": destination_id},
    )
    return gone.first() is not None


async def record(session: AsyncSession, destination_id: uuid.UUID, error: str | None) -> None:
    """What happened the last time, which is all an administrator sees of it."""
    await session.execute(
        sa.text(
            "UPDATE result_destinations SET last_error = :error, "
            "last_sent_at = CASE WHEN CAST(:error AS text) IS NULL THEN now() "
            "  ELSE last_sent_at END "
            "WHERE id = :id"
        ),
        {"id": destination_id, "error": error},
    )


async def claim(session: AsyncSession, *, limit: int, hold_seconds: int) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT destination_id, run_id, organization_id "
                    "FROM maintenance_claim_exports(:limit, make_interval(secs => :hold))"
                ),
                {"limit": limit, "hold": hold_seconds},
            )
        ).all()
    )


async def progress(
    session: AsyncSession, destination_id: uuid.UUID, run_id: uuid.UUID
) -> sa.Row[Any] | None:
    """The export with the run it is of, and the database's idea of the time."""
    return (
        await session.execute(
            sa.text(
                "SELECT e.sent_through, e.attempts, r.run_number, r.status, r.sla_result, "
                "  r.started_at, r.ended_at, t.name AS test_name, p.project_key, now() AS now, "
                "  COALESCE((r.configuration_snapshot->>'check')::bool, false) AS is_check "
                "FROM result_exports e "
                "JOIN test_runs r ON r.id = e.run_id "
                "JOIN performance_tests t ON t.id = r.performance_test_id "
                "JOIN projects p ON p.id = r.project_id "
                "WHERE e.destination_id = :destination AND e.run_id = :run"
            ),
            {"destination": destination_id, "run": run_id},
        )
    ).first()


async def advance(
    session: AsyncSession,
    destination_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    due_in: float,
    sent_through: datetime | None = None,
    attempts: int = 0,
    finished: bool = False,
) -> None:
    await session.execute(
        sa.text(
            "UPDATE result_exports SET due_at = now() + make_interval(secs => :due_in), "
            "  sent_through = COALESCE(:through, sent_through), attempts = :attempts, "
            "  finished = :finished "
            "WHERE destination_id = :destination AND run_id = :run"
        ),
        {
            "destination": destination_id,
            "run": run_id,
            "due_in": due_in,
            "through": sent_through,
            "attempts": attempts,
            "finished": finished,
        },
    )


async def put_back(
    session: AsyncSession, destination_id: uuid.UUID, run_id: uuid.UUID, *, due_in: float
) -> None:
    """It was claimed, and not worked on. Nothing else of it changes."""
    await session.execute(
        sa.text(
            "UPDATE result_exports SET due_at = now() + make_interval(secs => :due_in) "
            "WHERE destination_id = :destination AND run_id = :run"
        ),
        {"destination": destination_id, "run": run_id, "due_in": due_in},
    )


async def reports_only_controllers(session: AsyncSession, run_id: uuid.UUID) -> bool:
    """Whether groups are all this run has measured, so far."""
    return bool(
        await session.scalar(
            sa.text(
                "SELECT NOT EXISTS (SELECT 1 FROM performance_metrics "
                "WHERE run_id = :run AND metric_kind = 'histogram' "
                "  AND entity_type = 'transaction' "
                "  AND NOT COALESCE((tags->>'controller')::boolean, FALSE))"
            ),
            {"run": run_id},
        )
    )


async def windows(
    session: AsyncSession, run_id: uuid.UUID, *, after: datetime, through: datetime
) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT time, entity_id, sketch, tags FROM performance_metrics "
                    "WHERE run_id = :run AND time > :after AND time <= :through "
                    "  AND metric_kind = 'histogram' AND entity_type = 'transaction' "
                    "ORDER BY time, entity_id"
                ),
                {"run": run_id, "after": after, "through": through},
            )
        ).all()
    )
