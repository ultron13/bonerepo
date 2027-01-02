"""Sending results onward, while a run goes on and once more when it is over.

Driven by what is in the database and not by a message for each window. A message
can be lost between the commit and the sending of it; a row that says how far one
run has got cannot, and a receiver that was away is caught up with.

Nothing here can hold up a run: it reads what the metrics loop has already
written, on a loop of its own, and a receiver that answers slowly delays only
itself.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.exporting import influx
from plimsoll_api.repositories import destinations as repo
from plimsoll_api.routers.destinations import token_of
from plimsoll_worker.apart import Working, begin, under_way

logger = logging.getLogger(__name__)

AT_ONCE = 8
# One that is slow, with many runs, would otherwise have every place there is.
AT_ONCE_EACH = 2
# How long one slice may take before another worker assumes this one died.
HOLD_SECONDS = 120
EVERY_SECONDS = 5
# A window is sent once it has had time to be completed by every generator.
# Whatever comes later still is put right at the end.
SETTLED_AFTER = timedelta(seconds=15)
# The last windows of a run are still on their way when it is marked as ended.
OVER_AFTER = timedelta(seconds=30)
# Read a stretch at a time: a day's sketches do not fit in memory.
SLICE = timedelta(minutes=5)
# The times are the generators', whose clocks are not this one's.
CLOCKS_DIFFER = timedelta(minutes=2)
LONGEST_PAUSE_SECONDS = 300


async def export_due(working: Working) -> int:
    """Takes what is due and does not wait for it."""
    if (room := AT_ONCE - len(working)) <= 0:
        return 0
    async with session_for_org(None, NOTHING) as session:
        due = await repo.claim(session, limit=room, hold_seconds=HOLD_SECONDS)
    for row in due:
        to = f"exporting to {row.destination_id}"
        if under_way(working, to) >= AT_ONCE_EACH:
            async with session_for_org(row.organization_id, EVERYTHING) as session:
                await repo.put_back(session, row.destination_id, row.run_id, due_in=EVERY_SECONDS)
            continue
        begin(
            working,
            _export(row.organization_id, row.destination_id, row.run_id),
            f"{to} of run {row.run_id}",
        )
    return len(due)


async def _export(org_id: uuid.UUID, destination_id: uuid.UUID, run_id: uuid.UUID) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        destination = await repo.get(session, destination_id)
        progress = await repo.progress(session, destination_id, run_id)
    if destination is None or progress is None:
        return
    if progress.is_check:
        # One user's single pass is not a measurement, and would be drawn as one.
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.advance(session, destination_id, run_id, due_in=0, finished=True)
        return
    try:
        await _send(org_id, destination, run_id, progress)
    except influx.ExportFailed as exc:
        problem = str(exc)
    except Exception:
        logger.exception("exporting run %s to %s failed", run_id, destination_id)
        problem = "Something went wrong here. See the worker's log."
    else:
        return
    logger.warning("run %s was not sent to %s: %s", run_id, destination_id, problem)
    attempts = progress.attempts + 1
    pause = min(EVERY_SECONDS * 2**attempts, LONGEST_PAUSE_SECONDS)
    async with session_for_org(org_id, EVERYTHING) as session:
        await repo.record(session, destination_id, problem)
        await repo.advance(session, destination_id, run_id, due_in=pause, attempts=attempts)


async def _send(org_id: uuid.UUID, destination: Any, run_id: uuid.UUID, progress: Any) -> None:
    tags = influx.RunTags(progress.test_name, progress.project_key, str(progress.run_number))
    began = progress.started_at - CLOCKS_DIFFER
    # All of it again, once. A point written twice is one point, so this fills
    # what was missed and corrects what was sent before it was complete.
    over = progress.ended_at is not None and progress.now - progress.ended_at > OVER_AFTER
    after = began if over or progress.sent_through is None else progress.sent_through
    until = progress.ended_at + CLOCKS_DIFFER if over else progress.now - SETTLED_AFTER

    lines = []
    if progress.sent_through is None or over:
        text = f"Run {progress.run_number} started."
        lines.append(influx.event_line(tags, "started", text, progress.started_at))
    if over:
        result = f", {progress.sla_result}" if progress.sla_result else ""
        text = f"Run {progress.run_number} ended: {progress.status}{result}."
        lines.append(influx.event_line(tags, "ended", text, progress.ended_at))

    token = token_of(org_id, destination)
    allowed = get_settings().result_export_allow_private_addresses
    while True:
        through: datetime = min(after + SLICE, until)
        async with session_for_org(org_id, EVERYTHING) as session:
            rows = await repo.windows(session, run_id, after=after, through=through)
            only_controllers = await repo.reports_only_controllers(session, run_id)
        # Decoding sketches is arithmetic, and enough of it to be noticed.
        lines += await asyncio.to_thread(
            lambda found, only: list(influx.window_lines(tags, found, only_controllers=only)),
            rows,
            only_controllers,
        )
        if lines:
            await influx.send(destination.url, token, lines, allow_private=allowed)
        done = through >= until
        async with session_for_org(org_id, EVERYTHING) as session:
            if lines:
                await repo.record(session, destination.id, None)
            await repo.advance(
                session,
                destination.id,
                run_id,
                due_in=EVERY_SECONDS if done else HOLD_SECONDS,
                sent_through=through,
                finished=over and done,
            )
        if done:
            return
        after, lines = through, []
