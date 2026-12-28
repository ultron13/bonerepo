"""Removing what nothing will read again.

Two tables accumulate on every sign-in and were never cleared. A refresh
family is created each time somebody signs in and lives fourteen days; its
history grows once per rotation. Neither is read after the family is dead, and
neither was ever deleted -- so both grow with use and shrink never, which on a
long-lived instance is a table nobody chose to keep.

Deliberately not doing this to `audit_logs`. They are a compliance record, and
deleting one by default is a worse failure than the disk it costs: an
organisation that needed seven years and got ninety days finds out at exactly
the wrong moment. Retention there is opt-in, and the webhook export exists so
the durable copy can live in a SIEM that is built for keeping things.

How long metrics are kept is written in the database, in `metrics_retention()`,
where only the schema's owner can change it. This is what does the clearing.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import sqlalchemy as sa

from plimsoll_api.db.reach import NOTHING
from plimsoll_api.db.session import session_for_org

logger = logging.getLogger(__name__)


# A revoked family is kept briefly rather than removed at once: revocation is
# the theft signal, and somebody looking into one wants the family still there
# while they look.
# Long enough that no live run could own an exited generator, short enough
# that an orphan is gone before anybody trips over its name.
ABANDONED_AFTER = timedelta(hours=6)


async def reap_abandoned_generators(runtime: Any) -> int:
    """Remove generators whose run ended while nothing was watching.

    A run ending reaps its own, so this only finds the ones left by a worker
    that died mid-flight: a container the database never recorded, that
    nothing afterwards looks for, holding a deterministic name that a retry of
    the same ordinal would collide with.

    Only the Docker runtime has these. On Kubernetes a pod carries
    activeDeadlineSeconds and the cluster ends it, which is the same idea
    expressed by something better placed to do it.
    """
    finder = getattr(runtime, "abandoned", None)
    if finder is None:
        return 0
    handles = await finder(ABANDONED_AFTER)
    if handles:
        await runtime.teardown(handles)
    return len(handles)


async def purge_dead_sessions() -> int:
    """Delete finished refresh families and their history. Returns the count.

    Through a `SECURITY DEFINER` function, because the work crosses every
    organisation and row-level security is forced on both tables. The
    alternative was a superuser connection living in the worker for the sake
    of one DELETE; the function can do exactly this and nothing else, and the
    grace periods are inside it rather than passed to it.
    """
    async with session_for_org(None, NOTHING) as session:
        removed = await session.scalar(sa.text("SELECT maintenance_purge_dead_sessions()"))
    return int(removed or 0)


async def purge_receipts() -> int:
    """Metric receipts old enough that no message naming them can still come,
    and idempotency keys past their promise."""
    async with session_for_org(None, NOTHING) as session:
        return int(await session.scalar(sa.text("SELECT maintenance_purge_receipts()")) or 0)


# Ten million rows an hour, which is far more than an hour can write. A first
# clearing of a large backlog takes several, and holds nothing up meanwhile.
PURGE_BATCHES = 1000


async def purge_metrics() -> int:
    """Metric windows past their retention, a batch to a transaction."""
    removed = 0
    for _ in range(PURGE_BATCHES):
        async with session_for_org(None, NOTHING) as session:
            batch = int(await session.scalar(sa.text("SELECT maintenance_purge_metrics()")) or 0)
        removed += batch
        if batch == 0:
            break
    return removed
