"""Reading merged windows back.

Deliberately dumb: this returns sketches and scalars, and computes nothing.
A percentile in this file would be a percentile computed per window and then
combined, which is the exact mistake ADR-0004 forbids.
"""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession


async def windows_for_run(session: AsyncSession, run_id: uuid.UUID) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT time, entity_id, sketch, tags "
                    "FROM performance_metrics "
                    "WHERE run_id = :run AND metric_kind = 'histogram' "
                    "  AND entity_type = 'transaction' "
                    "ORDER BY entity_id, time"
                ),
                {"run": run_id},
            )
        ).all()
    )


async def samples_stored(session: AsyncSession, run_id: uuid.UUID) -> int:
    """Everything counted, groups included: what the generators count too."""
    stored = await session.scalar(
        sa.text(
            "SELECT COALESCE(SUM((tags->>'count')::bigint), 0)::bigint FROM performance_metrics "
            "WHERE run_id = :run AND metric_kind = 'histogram' AND entity_type = 'transaction'"
        ),
        {"run": run_id},
    )
    return int(stored or 0)


async def recent_errors(
    session: AsyncSession, run_id: uuid.UUID, *, seconds: int
) -> list[sa.Row[Any]]:
    """Requests and failures in each of the run's latest windows.

    Counted back from its newest window and not from now: the times are the
    generators', and what they sent may still be on its way.
    """
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT time, "
                    "  SUM((tags->>'count')::bigint)::bigint AS requests, "
                    "  SUM((tags->>'errorCount')::bigint)::bigint AS errors "
                    "FROM performance_metrics "
                    "WHERE run_id = :run AND metric_kind = 'histogram' "
                    "  AND entity_type = 'transaction' "
                    # A group of requests timed together is not a request.
                    "  AND NOT COALESCE((tags->>'controller')::boolean, FALSE) "
                    "  AND time > (SELECT max(time) FROM performance_metrics WHERE run_id = :run) "
                    "             - make_interval(secs => :seconds) "
                    "GROUP BY time"
                ),
                {"run": run_id, "seconds": seconds},
            )
        ).all()
    )
