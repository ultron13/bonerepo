"""The run each test is held against."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def get(session: AsyncSession, test_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(
            sa.text(
                "SELECT b.run_id, r.run_number, b.tolerance_percent, b.gate, b.created_at "
                "FROM baselines b JOIN test_runs r ON r.id = b.run_id "
                "WHERE b.performance_test_id = :test"
            ),
            {"test": test_id},
        )
    ).first()


async def put(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    run: Any,
    tolerance_percent: int,
    gate: bool,
    created_by: uuid.UUID | None,
) -> None:
    await session.execute(
        sa.text(
            "INSERT INTO baselines (id, organization_id, project_id, performance_test_id, "
            "  run_id, tolerance_percent, gate, created_by) "
            "VALUES (:id, :org, :project, :test, :run, :tolerance, :gate, :by) "
            "ON CONFLICT (performance_test_id) DO UPDATE SET run_id = EXCLUDED.run_id, "
            "  tolerance_percent = EXCLUDED.tolerance_percent, gate = EXCLUDED.gate, "
            "  created_by = EXCLUDED.created_by, created_at = now()"
        ),
        {
            "id": uuid.uuid4(),
            "org": org_id,
            "project": run.project_id,
            "test": run.performance_test_id,
            "run": run.id,
            "tolerance": tolerance_percent,
            "gate": gate,
            "by": created_by,
        },
    )


async def remove(session: AsyncSession, test_id: uuid.UUID) -> bool:
    row = (
        await session.execute(
            sa.text("DELETE FROM baselines WHERE performance_test_id = :test RETURNING id"),
            {"test": test_id},
        )
    ).first()
    return row is not None
