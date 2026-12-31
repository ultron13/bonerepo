"""Reading merged windows back.

Deliberately dumb: this returns sketches and scalars, and computes nothing.
A percentile in this file would be a percentile computed per window and then
combined, which is the exact mistake ADR-0004 forbids.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_contracts.metrics import WINDOW_SECONDS

OF_THE_RUN = (
    "FROM performance_metrics WHERE run_id = :run AND metric_kind = 'histogram' "
    "AND entity_type = 'transaction' "
)
# So many are in memory at once, whatever the length of the run.
AT_ONCE = 1_000


async def _in_parts(
    session: AsyncSession, query: str, values: dict[str, Any]
) -> AsyncIterator[Sequence[sa.Row[Any]]]:
    found = await session.stream(sa.text(query), values, execution_options={"yield_per": AT_ONCE})
    async for rows in found.partitions(AT_ONCE):
        yield rows


def windows_by_name(
    session: AsyncSession, run_id: uuid.UUID, *, since: datetime | None = None
) -> AsyncIterator[Sequence[sa.Row[Any]]]:
    """All of one name together, and in order of time."""
    return _in_parts(
        session,
        f"SELECT time, entity_id, sketch, tags {OF_THE_RUN}"
        + ("AND time >= :since " if since else "")
        + "ORDER BY entity_id, time",
        {"run": run_id, **({"since": since} if since else {})},
    )


def windows_by_time(
    session: AsyncSession, run_id: uuid.UUID
) -> AsyncIterator[Sequence[sa.Row[Any]]]:
    return _in_parts(
        session,
        f"SELECT time, entity_id, sketch, tags {OF_THE_RUN}ORDER BY time",
        {"run": run_id},
    )


async def names(session: AsyncSession, run_id: uuid.UUID) -> dict[str, bool]:
    """Each, and whether it is a group of requests timed together. The most asked first."""
    found = await session.execute(
        sa.text(
            "SELECT entity_id, "
            "  bool_or(COALESCE((tags->>'controller')::boolean, FALSE)) AS is_group "
            f"{OF_THE_RUN}GROUP BY entity_id "
            "ORDER BY SUM((tags->>'count')::bigint) DESC, entity_id"
        ),
        {"run": run_id},
    )
    return {row.entity_id: row.is_group for row in found}


async def times(session: AsyncSession, run_id: uuid.UUID, *, but: list[str]) -> list[datetime]:
    """When there are windows, of any name but these."""
    found = await session.scalars(
        sa.text(f"SELECT DISTINCT time {OF_THE_RUN}AND NOT entity_id = ANY(:but) ORDER BY time"),
        {"run": run_id, "but": but},
    )
    return list(found)


async def began(session: AsyncSession, run_id: uuid.UUID) -> float | None:
    """When the first request did. A window from an old generator is known to its start."""
    said = await session.scalar(
        sa.text(
            "SELECT min(COALESCE(NULLIF((tags->>'began')::float8, 0), extract(epoch FROM time))) "  # noqa: S608
            f"{OF_THE_RUN}"
        ),
        {"run": run_id},
    )
    return None if said is None else float(said)


async def ended(session: AsyncSession, run_id: uuid.UUID) -> float | None:
    """When the last request did, and no later than the last window."""
    said = await session.scalar(
        sa.text(
            "SELECT least(max(starts) + :window, max(COALESCE(ended, starts + :window))) FROM ("  # noqa: S608
            "  SELECT extract(epoch FROM time)::float8 AS starts, "
            f"    NULLIF((tags->>'ended')::float8, 0) AS ended {OF_THE_RUN}) AS w"
        ),
        {"run": run_id, "window": float(WINDOW_SECONDS)},
    )
    return None if said is None else float(said)


async def users_there(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    since: datetime,
    before: datetime,
    may_miss: float,
    may_miss_people: int,
) -> list[sa.Row[Any]]:
    """For each generator, in how many of its windows it had fewer users than it was given,
    and how few that was.

    Fewer than it once had, or fewer than it was given by more than `may_miss_people`: a plan
    that shares its users out between groups may round some away, and those never were there.
    """
    return list(
        (
            await session.execute(
                sa.text(
                    "WITH seen AS ("  # noqa: S608
                    "  SELECT time, u.key::int AS ordinal, max(u.value::int) AS users "
                    "  FROM (SELECT time, CASE WHEN jsonb_typeof(tags->'users') = 'object' "
                    f"           THEN tags->'users' ELSE '{{}}' END AS there {OF_THE_RUN}) w "
                    "  CROSS JOIN LATERAL jsonb_each_text(w.there) u GROUP BY 1, 2), "
                    "against AS ("
                    "  SELECT s.*, g.assigned_users AS given, "
                    "    max(s.users) OVER (PARTITION BY s.ordinal) AS most "
                    "  FROM seen s JOIN run_generators g "
                    "    ON g.run_id = :run AND g.ordinal = s.ordinal AND g.status <> 'LOST'), "
                    "held AS ("
                    "  SELECT *, users < given AND ("
                    "    users < (1 - CAST(:share AS float8)) * most "
                    "    OR given - users > greatest(CAST(:people AS float8), "
                    "                                CAST(:share AS float8) * given)) AS short "
                    "  FROM against WHERE time >= :since AND time < :before) "
                    "SELECT ordinal, given, count(*) AS windows, "
                    "  count(*) FILTER (WHERE short) AS short, "
                    "  min(users) FILTER (WHERE short) AS fewest "
                    "FROM held GROUP BY ordinal, given ORDER BY ordinal"
                ),
                {
                    "run": run_id,
                    "since": since,
                    "before": before,
                    "share": may_miss,
                    "people": may_miss_people,
                },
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
