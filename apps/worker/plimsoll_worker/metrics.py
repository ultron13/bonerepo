"""Merging sketches across generators, and writing what they say.

This is where invariant 2 lives. Two generators reporting the same window
produce one row whose sketch is the sum of theirs -- never two rows, and never
an average of two percentiles. The ordinal is deliberately absent from the key:
dropping it is the merge.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import sqlalchemy as sa
from hdrh.histogram import HdrHistogram
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.messaging import ERRORS_KIND, Delivery
from plimsoll_contracts.metrics import (
    MetricKind,
    clip_label,
    decode_sketch,
    from_bytes,
    new_sketch,
    to_bytes,
)

logger = logging.getLogger(__name__)

METRIC_NAME = "transaction.duration"
ENTITY_TYPE = "transaction"


@dataclass
class MergedWindow:
    organization_id: uuid.UUID
    run_id: uuid.UUID
    transaction: str
    window_start: str
    count: int
    error_count: int
    minimum: int
    maximum: int
    total: int
    sketch: HdrHistogram
    controller: bool = False
    began: float | None = None
    ended: float | None = None
    # By generator. The one thing that is not merged away: two halves of one window
    # from one generator are the same users, and from two generators they are not.
    users: dict[str, int] = field(default_factory=dict)


def _most(one: dict[str, int], other: dict[str, int]) -> dict[str, int]:
    return {name: max(one.get(name, 0), other.get(name, 0)) for name in one.keys() | other.keys()}


def _widest(
    choose: Callable[[float, float], float], one: float | None, other: float | None
) -> float | None:
    if one is None or other is None:
        return one if other is None else other
    return choose(one, other)


def _time(said: str | None) -> float | None:
    return float(said) if said else None


def merge_batch(messages: list[dict[str, str]]) -> list[MergedWindow]:
    """One row per (run, transaction, window), whoever reported it."""
    merged: dict[tuple[str, str, str], MergedWindow] = {}
    for message in messages:
        transaction = clip_label(message["transaction"])
        key = (message["runId"], transaction, message["windowStart"])
        row = merged.get(key)
        if row is None:
            row = merged[key] = MergedWindow(
                organization_id=uuid.UUID(message["organizationId"]),
                run_id=uuid.UUID(message["runId"]),
                transaction=transaction,
                window_start=message["windowStart"],
                count=0,
                error_count=0,
                minimum=int(message["min"]),
                maximum=0,
                total=0,
                sketch=new_sketch(),
                controller=bool(message.get("controller")),
            )
        row.sketch.add(decode_sketch(message["sketch"]))
        row.count += int(message["count"])
        row.error_count += int(message["errorCount"])
        row.total += int(message["total"])
        row.minimum = min(row.minimum, int(message["min"]))
        row.maximum = max(row.maximum, int(message["max"]))
        row.began = _widest(min, row.began, _time(message.get("began")))
        row.ended = _widest(max, row.ended, _time(message.get("ended")))
        if message.get("users"):
            row.users = _most(row.users, {message["ordinal"]: int(message["users"])})
    return list(merged.values())


def windows_in(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """The metric windows, without any that cannot be read. One bad message
    must not take the rest of its batch with it."""
    readable = []
    for message in messages:
        if message.get("kind") == ERRORS_KIND:
            continue
        try:
            merge_batch([message])
        except Exception:
            logger.warning("dropping an unreadable metric window for run %s", message.get("runId"))
            continue
        readable.append(message)
    return readable


async def claim_runs(session: AsyncSession, deliveries: list[Delivery]) -> None:
    """One writer per run at a time, until this transaction ends.

    Two workers read the same stream, so two generators' halves of one window can
    be in two hands. Each would find no row, each would insert one, and the second
    would be refused with everything else it was holding. Locking the row cannot
    help while there is no row to lock.

    Taken in one order, so that two batches sharing two runs cannot each hold what
    the other is waiting for.
    """
    for run_id in sorted({item.payload.get("runId", "") for item in deliveries}):
        await session.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:run, 0))"),
            {"run": f"metrics:{run_id}"},
        )


async def unseen(
    session: AsyncSession, org_id: uuid.UUID, deliveries: list[Delivery]
) -> list[dict[str, str]]:
    """The messages not merged before, claiming them in the same step.

    A frame can arrive twice -- resent by an agent that lost its connection
    before the acknowledgement, or read again after a worker died -- and the
    receipt is the same both times.
    """
    fresh = []
    for delivery in deliveries:
        receipt = delivery.payload.get("receipt") or f"delivery:{delivery.id}"
        claimed = await session.scalar(
            sa.text(
                "INSERT INTO metric_receipts (receipt, organization_id) VALUES (:receipt, :org) "
                "ON CONFLICT (receipt) DO NOTHING RETURNING receipt"
            ),
            {"receipt": receipt[:255], "org": org_id},
        )
        if claimed is not None:
            fresh.append(delivery.payload)
    return fresh


async def write(session: AsyncSession, rows: list[MergedWindow]) -> list[MergedWindow]:
    """One row per window, merged on conflict.

    Two generators reporting the same window may arrive in different reads, and
    at-least-once delivery means a batch may arrive twice. Both land here, so
    the stored sketch is read, merged with the incoming one, and written back
    inside the same transaction. Replacing would discard the other generator's
    samples; appending is what the unique index now forbids.

    The caller holds the run (`claim_runs`): nothing else is writing it.

    Because merging adds, the caller passes only what `unseen` returned, in this
    same transaction.

    Returns what is now stored for each key, not what arrived. A window can be
    written more than once -- samples belonging to it may be read after it was
    drained -- and a live subscriber told the increment rather than the total
    would show a smaller number than the results endpoint does.
    """
    stored: list[MergedWindow] = []
    for row in rows:
        window = datetime.fromisoformat(row.window_start)
        existing = (
            await session.execute(
                sa.text(
                    "SELECT sketch, tags FROM performance_metrics "
                    "WHERE run_id = :run AND entity_id = :entity AND time = :window"
                ),
                {"run": row.run_id, "entity": row.transaction, "window": window},
            )
        ).first()

        merged = row.sketch
        count, errors, total = row.count, row.error_count, row.total
        minimum, maximum = row.minimum, row.maximum
        began, ended, users = row.began, row.ended, row.users
        if existing is not None:
            merged = new_sketch()
            merged.add(from_bytes(existing.sketch))
            merged.add(row.sketch)
            previous = existing.tags or {}
            count += int(previous.get("count", 0))
            errors += int(previous.get("errorCount", 0))
            total += int(previous.get("total", 0))
            minimum = min(minimum, int(previous.get("min", minimum)))
            maximum = max(maximum, int(previous.get("max", 0)))
            began = _widest(min, began, previous.get("began"))
            ended = _widest(max, ended, previous.get("ended"))
            users = _most(users, previous.get("users") or {})

        tags = json.dumps(
            {
                "count": count,
                "errorCount": errors,
                "min": minimum,
                "max": maximum,
                "total": total,
                "controller": row.controller,
                "began": began,
                "ended": ended,
                "users": users,
            }
        )
        parameters = {
            "window": window,
            "org": row.organization_id,
            "run": row.run_id,
            "name": METRIC_NAME,
            "kind": str(MetricKind.HISTOGRAM),
            "entity_type": ENTITY_TYPE,
            "entity": row.transaction,
            # A histogram row carries a sketch, never a value: exactly one of
            # the two is populated, decided by the kind.
            "value": None,
            "sketch": to_bytes(merged),
            "tags": tags,
        }
        stored.append(
            MergedWindow(
                organization_id=row.organization_id,
                run_id=row.run_id,
                transaction=row.transaction,
                window_start=row.window_start,
                count=count,
                error_count=errors,
                minimum=minimum,
                maximum=maximum,
                total=total,
                sketch=merged,
                controller=row.controller,
                began=began,
                ended=ended,
                users=users,
            )
        )
        if existing is None:
            await session.execute(
                sa.text(
                    "INSERT INTO performance_metrics "
                    "(time, organization_id, run_id, metric_name, metric_kind, "
                    " entity_type, entity_id, value, sketch, tags) "
                    "VALUES (:window, :org, :run, :name, :kind, "
                    "        :entity_type, :entity, :value, :sketch, CAST(:tags AS jsonb))"
                ),
                parameters,
            )
        else:
            await session.execute(
                sa.text(
                    "UPDATE performance_metrics "
                    "SET sketch = :sketch, tags = CAST(:tags AS jsonb) "
                    "WHERE run_id = :run AND entity_id = :entity AND time = :window"
                ),
                parameters,
            )
    return stored
