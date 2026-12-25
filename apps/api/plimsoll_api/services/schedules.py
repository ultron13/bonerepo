"""Making, stopping and reading schedules. Starting their runs is the worker's."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api import scheduling
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import schedules as repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit, performance_tests
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.schedules import Schedule, ScheduleInput

MOST = 500
SHOWN = 3


def response(row: Any) -> Schedule:
    if not row.enabled or row.next_run_at is None:
        coming = []
    elif row.cron is None:
        coming = [row.next_run_at]
    else:
        coming = [
            row.next_run_at,
            *scheduling.upcoming(row.cron, row.timezone, row.next_run_at, SHOWN - 1),
        ]
    return Schedule(
        id=row.id,
        test_id=row.performance_test_id,
        cron=row.cron,
        at=row.run_at,
        timezone=row.timezone,
        enabled=row.enabled,
        upcoming=[moment.astimezone(UTC) for moment in coming],
        runs_as=row.runs_as_email,
        last_run_id=row.last_run_id,
        last_error=row.last_error,
        last_error_at=row.last_error_at,
        created_at=row.created_at,
    )


def _person(principal: AccessClaims) -> uuid.UUID:
    """A key can be revoked, and what it had set going would go on without it."""
    if principal.user_id is None or principal.api_key_id is not None:
        raise PlimsollError(
            ErrorCode.PERMISSION_DENIED,
            "A schedule is made by a person and not by an API key. A pipeline has a schedule "
            "of its own.",
        )
    return principal.user_id


async def require(session: AsyncSession, schedule_id: uuid.UUID) -> Any:
    row = await repo.get(session, schedule_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such schedule.")
    return row


async def create(
    session: AsyncSession, principal: AccessClaims, test_id: uuid.UUID, body: ScheduleInput
) -> Schedule:
    person = _person(principal)
    await performance_tests.require_live(session, test_id)
    if await repo.count(session) >= MOST:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED, f"An organisation has at most {MOST} schedules."
        )
    now = datetime.now(UTC)
    try:
        scheduling.zone(body.timezone)
        if body.cron is not None:
            scheduling.check(body.cron, body.timezone, now)
            [first] = scheduling.upcoming(body.cron, body.timezone, now)
        else:
            assert body.at is not None
            first = body.at
            if first <= now:
                raise scheduling.BadSchedule("That time has passed.")
    except scheduling.BadSchedule as exc:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc
    schedule_id = uuid.uuid4()
    await repo.insert(
        session,
        id=schedule_id,
        organization_id=principal.organization_id,
        test_id=test_id,
        cron=body.cron,
        run_at=body.at,
        timezone=body.timezone,
        runs_as=person,
        next_run_at=first,
    )
    await audit.record(
        session,
        principal=principal,
        action="schedule.created",
        entity_type="schedule",
        entity_id=schedule_id,
        metadata={"testId": str(test_id), **body.model_dump(mode="json")},
    )
    return response(await require(session, schedule_id))


async def switch(
    session: AsyncSession, principal: AccessClaims, schedule_id: uuid.UUID, enabled: bool
) -> Schedule:
    person = _person(principal)
    row = await require(session, schedule_id)
    if row.enabled == enabled:
        return response(row)
    coming = row.next_run_at
    if enabled:
        now = datetime.now(UTC)
        if row.cron is not None:
            # Not what it missed while it was off.
            [coming] = scheduling.upcoming(row.cron, row.timezone, now)
        elif row.next_run_at is None or row.next_run_at <= now:
            raise PlimsollError(ErrorCode.VALIDATION_FAILED, "That time has passed.")
    await repo.switch(
        session,
        schedule_id,
        enabled=enabled,
        next_run_at=coming,
        runs_as=person if enabled else None,
    )
    await audit.record(
        session,
        principal=principal,
        action="schedule.resumed" if enabled else "schedule.paused",
        entity_type="schedule",
        entity_id=schedule_id,
    )
    return response(await require(session, schedule_id))


async def delete(session: AsyncSession, principal: AccessClaims, schedule_id: uuid.UUID) -> None:
    await require(session, schedule_id)
    await repo.delete(session, schedule_id)
    await audit.record(
        session,
        principal=principal,
        action="schedule.deleted",
        entity_type="schedule",
        entity_id=schedule_id,
    )
