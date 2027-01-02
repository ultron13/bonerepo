"""Telling people how a run ended, on a loop of its own: a service that is slow or gone
delays nothing but its own messages."""

from __future__ import annotations

import logging
import uuid

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.notifying import message
from plimsoll_api.notifying.send import NotSent, send
from plimsoll_api.repositories import notifications as repo
from plimsoll_api.routers.notifications import target_of
from plimsoll_contracts.notifications import ChannelKind, Tell
from plimsoll_worker.apart import Working, begin

logger = logging.getLogger("plimsoll.worker")

AT_ONCE = 20
# A minute, four, nine and sixteen apart: half an hour in all.
ATTEMPTS = 5


async def notify_due(working: Working) -> int:
    """Takes what is due and does not wait for it: a service that hangs makes nobody
    else's message late."""
    if (room := AT_ONCE - len(working)) <= 0:
        return 0
    async with session_for_org(None, NOTHING) as session:
        claimed = await repo.claim(session, limit=room, attempts=ATTEMPTS)
    for item in claimed:
        begin(
            working,
            _tell(item.organization_id, item.channel_id, item.run_id, item.attempts),
            f"telling channel {item.channel_id} of run {item.run_id}",
        )
    return len(claimed)


async def _tell(org_id: uuid.UUID, channel_id: uuid.UUID, run_id: uuid.UUID, attempt: int) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        channel = await repo.get(session, channel_id)
        run = await repo.run_with_names(session, run_id)
    if channel is None or run is None:
        return
    if run.is_check:
        # Somebody is writing a plan, and looking at it. Nobody else has to know.
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.finish(session, channel_id, run_id)
        return
    said = message.about(
        run,
        test=run.test_name,
        project=run.project_name,
        link=f"{get_settings().public_web_url.rstrip('/')}/runs/{run.id}",
    )
    error = None
    if said.problem or channel.tell == Tell.EVERYTHING:
        try:
            await send(ChannelKind(channel.kind), target_of(channel), said)
        except NotSent as exc:
            error = str(exc)
            logger.warning("channel %s was not told of run %s: %s", channel_id, run_id, exc)
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.record(session, channel_id, error)
    if error is None or attempt >= ATTEMPTS:
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.finish(session, channel_id, run_id)
