"""The points of a run's charts. Nothing is computed here."""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def through(session: AsyncSession, run_id: uuid.UUID) -> datetime | None:
    """How far they have been made, or None when there are none yet."""
    said: datetime | None = await session.scalar(
        sa.text("SELECT through FROM run_timelines WHERE run_id = :run AND transaction = ''"),
        {"run": run_id},
    )
    return said


async def kept(session: AsyncSession, run_id: uuid.UUID, wanted: str) -> list[sa.Row[Any]]:
    """Every name, and the points of the one that is wanted and of all requests."""
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT transaction, through, complete, "
                    "  CASE WHEN transaction IN ('', :wanted) THEN points END AS points "
                    "FROM run_timelines WHERE run_id = :run ORDER BY transaction"
                ),
                {"run": run_id, "wanted": wanted},
            )
        ).all()
    )


async def names(session: AsyncSession, run_id: uuid.UUID) -> set[str]:
    found = await session.scalars(
        sa.text("SELECT transaction FROM run_timelines WHERE run_id = :run"), {"run": run_id}
    )
    return set(found)


async def append(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    run_id: uuid.UUID,
    transaction: str,
    points: list[Any],
    through: datetime,
) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO run_timelines AS t "
            "(run_id, organization_id, transaction, points, through) "
            "VALUES (:run, :org, :transaction, CAST(:points AS jsonb), :through) "
            "ON CONFLICT (run_id, transaction) DO UPDATE "
            "SET points = t.points || EXCLUDED.points, through = EXCLUDED.through "
            # Told twice, it is drawn once.
            "WHERE t.through < EXCLUDED.through AND NOT t.complete"
        ),
        {
            "run": run_id,
            "org": org_id,
            "transaction": transaction,
            "points": json.dumps(points),
            "through": through,
        },
    )


async def replace(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    run_id: uuid.UUID,
    series: dict[str, list[Any]],
    through: datetime,
) -> None:
    """All of them, once and for all."""
    await session.execute(sa.text("DELETE FROM run_timelines WHERE run_id = :run"), {"run": run_id})
    if not series:
        return
    await session.execute(
        sa.text(
            "INSERT INTO run_timelines "
            "(run_id, organization_id, transaction, points, through, complete) "
            "VALUES (:run, :org, :transaction, CAST(:points AS jsonb), :through, TRUE)"
        ),
        [
            {
                "run": run_id,
                "org": org_id,
                "transaction": name,
                "points": json.dumps(points),
                "through": through,
            }
            for name, points in series.items()
        ],
    )


async def windows(
    session: AsyncSession, run_id: uuid.UUID, *, since: datetime | None, before: datetime | None
) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT time, entity_id, sketch, tags FROM performance_metrics "  # noqa: S608
                    "WHERE run_id = :run AND metric_kind = 'histogram' "
                    "  AND entity_type = 'transaction' "
                    + ("AND time >= :since " if since else "")
                    + ("AND time < :before " if before else "")
                    + "ORDER BY time"
                ),
                {
                    "run": run_id,
                    **({"since": since} if since else {}),
                    **({"before": before} if before else {}),
                },
            )
        ).all()
    )


async def first_window(session: AsyncSession, run_id: uuid.UUID) -> datetime | None:
    said: datetime | None = await session.scalar(
        sa.text(
            "SELECT min(time) FROM performance_metrics "
            "WHERE run_id = :run AND metric_kind = 'histogram' AND entity_type = 'transaction'"
        ),
        {"run": run_id},
    )
    return said
