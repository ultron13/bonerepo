"""Starting what is due, on a loop of its own.

How often a schedule is looked at does not decide how often it runs: a run is unique for
its schedule and its time, so a worker that dies between starting one and saying so
costs nothing.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from plimsoll_api import scheduling
from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.notifying import message
from plimsoll_api.notifying.send import NotSent, send
from plimsoll_api.repositories import notifications as channels_repo
from plimsoll_api.repositories import projects as projects_repo
from plimsoll_api.repositories import schedules as repo
from plimsoll_api.repositories import users_admin
from plimsoll_api.routers.notifications import target_of
from plimsoll_api.security.permissions import Permission, permissions_in
from plimsoll_api.security.reach import session_for
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import starting
from plimsoll_api.services.runs import Scheduled
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.notifications import ChannelKind

logger = logging.getLogger("plimsoll.worker")

AT_ONCE = 10
# A nightly test must not begin in the middle of the morning because a server was down
# all night. For this long it is tried again: generators may be busy, Git may be away.
GRACE = timedelta(minutes=15)
TRY_AGAIN_SECONDS = 60
# A word that did not get through is tried again this much later.
TELL_AFTER = (0, 5, 20)


async def start_due(working: set[asyncio.Task[None]]) -> int:
    """Takes what is due and does not wait for it: a Git host that hangs, or a chat
    that is away, makes nobody else's test late."""
    if (room := AT_ONCE - len(working)) <= 0:
        return 0
    async with session_for_org(None, NOTHING) as session:
        claimed = await repo.claim(session, limit=room)

    async def one(item: Any) -> None:
        try:
            await start_one(item.organization_id, item.id)
        except Exception:
            # Held for two minutes, and then anybody's again.
            logger.exception("schedule %s could not be looked at", item.id)

    for item in claimed:
        task = asyncio.create_task(one(item))
        working.add(task)
        task.add_done_callback(working.discard)
    return len(claimed)


def _why(exc: PlimsollError) -> str:
    checks = (exc.details or {}).get("checks") or []
    failed = [str(check["detail"]) for check in checks if check.get("status") == "FAIL"]
    return " ".join([exc.message, *failed])


async def start_one(org_id: uuid.UUID, schedule_id: uuid.UUID) -> None:
    now = datetime.now(UTC)
    async with session_for_org(org_id, EVERYTHING) as session:
        row = await repo.get(session, schedule_id)
        if row is None or not row.enabled or row.next_run_at is None:
            return
        due = row.next_run_at
        run_id = await repo.run_for(session, schedule_id, due)
        busy = await repo.still_running(session, schedule_id)
        person = await users_admin.get(session, row.runs_as)

    if run_id is not None:
        await _move_on(org_id, row, due, run_id=run_id)
        return
    late = now - due
    if late > GRACE:
        if row.last_error_at is not None and row.last_error_at >= due:
            reason = row.last_error
        else:
            reason = "No worker was running at that time."
        await _give_up(org_id, row, due, reason)
        return

    # With what they may do today, and not on the day they made it.
    principal = AccessClaims(
        user_id=row.runs_as,
        organization_id=org_id,
        role=person.org_role if person is not None and person.status == "ACTIVE" else "",
    )
    async with session_for(principal) as session:
        held = await permissions_in(session, principal, "project_id", row.project_id)
    if held is None or Permission.TEST_EXECUTE not in held:
        await _switch_off(
            org_id,
            row,
            due,
            f"{row.runs_as_email}, whose schedule this is, can no longer run tests in this "
            "project. Somebody who can may turn it on again.",
        )
        return
    try:
        if busy is not None:
            raise PlimsollError(
                ErrorCode.TEST_NOT_RUNNABLE, f"Run {busy}, which it started before, has not ended."
            )
        run = await starting.start(
            row.performance_test_id, principal, scheduled=Scheduled(schedule_id, due)
        )
    except IntegrityError:
        # Another worker had it as well, and was first. It is looked at once more, and
        # found.
        logger.info("schedule %s was already started for %s", schedule_id, due)
        return
    except PlimsollError as exc:
        if exc.code is ErrorCode.NOT_FOUND:
            await _switch_off(org_id, row, due, _why(exc))
            return
        logger.warning("schedule %s did not start: %s", schedule_id, _why(exc))
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.try_later(
                session, schedule_id, due=due, seconds=TRY_AGAIN_SECONDS, error=_why(exc)
            )
        return
    logger.info("schedule %s started run %s", schedule_id, run.id)
    await _move_on(org_id, row, due, run_id=run.id)


async def _move_on(
    org_id: uuid.UUID,
    row: Any,
    due: datetime,
    *,
    run_id: uuid.UUID | None = None,
    error: str | None = None,
) -> bool:
    coming = (
        scheduling.upcoming(row.cron, row.timezone, max(due, datetime.now(UTC)))
        if row.cron is not None
        else []
    )
    async with session_for_org(org_id, EVERYTHING) as session:
        return await repo.move_on(
            session,
            row.id,
            due=due,
            next_run_at=coming[0] if coming else None,
            run_id=run_id,
            error=error,
        )


async def _give_up(org_id: uuid.UUID, row: Any, due: datetime, reason: str) -> None:
    if await _move_on(org_id, row, due, error=reason):
        await _tell(org_id, row, due, reason)


async def _switch_off(org_id: uuid.UUID, row: Any, due: datetime, reason: str) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        await repo.switch(session, row.id, enabled=False, next_run_at=None, error=reason)
    await _tell(org_id, row, due, reason)


async def _tell(org_id: uuid.UUID, row: Any, due: datetime, reason: str) -> None:
    """Everybody who is told of this project's runs: a run that never was is the one
    nobody notices."""
    async with session_for_org(org_id, EVERYTHING) as session:
        channels = await channels_repo.list_all(session)
        project = await projects_repo.get(session, row.project_id)
    said = message.not_started(
        test=row.test_name,
        project=project.name if project is not None else "",
        when=due.astimezone(scheduling.zone(row.timezone)).strftime("%d %B %H:%M"),
        reason=reason,
        link=f"{get_settings().public_web_url.rstrip('/')}/tests/{row.performance_test_id}",
    )
    for channel in channels:
        if channel.project_id not in (None, row.project_id):
            continue
        error: str | None = None
        for wait in TELL_AFTER:
            await asyncio.sleep(wait)
            try:
                await send(ChannelKind(channel.kind), target_of(channel), said)
                error = None
                break
            except NotSent as exc:
                error = str(exc)
        async with session_for_org(org_id, EVERYTHING) as session:
            await channels_repo.record(session, channel.id, error)
