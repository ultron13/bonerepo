from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response

from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.repositories import schedules as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.services import performance_tests
from plimsoll_api.services import schedules as service
from plimsoll_contracts.schedules import Schedule, ScheduleInput, ScheduleList, ScheduleUpdate

router = APIRouter(tags=["schedules"])

READ = [Depends(requires(Permission.TEST_READ, of="test_id"))]
WRITE = [Depends(requires(Permission.TEST_WRITE, of="test_id"))]
CHANGE = [Depends(requires(Permission.TEST_WRITE, of="schedule_id"))]


@router.get("/api/v1/tests/{test_id}/schedules", response_model=ScheduleList, dependencies=READ)
async def list_schedules(test_id: uuid.UUID, session: TenantSession) -> ScheduleList:
    await performance_tests.require(session, test_id)
    return ScheduleList(
        items=[service.response(row) for row in await repo.for_test(session, test_id)]
    )


@router.post(
    "/api/v1/tests/{test_id}/schedules",
    response_model=Schedule,
    status_code=201,
    dependencies=WRITE,
)
async def create_schedule(
    test_id: uuid.UUID, body: ScheduleInput, principal: CurrentPrincipal, session: TenantSession
) -> Schedule:
    return await service.create(session, principal, test_id, body)


@router.patch("/api/v1/schedules/{schedule_id}", response_model=Schedule, dependencies=CHANGE)
async def switch_schedule(
    schedule_id: uuid.UUID,
    body: ScheduleUpdate,
    principal: CurrentPrincipal,
    session: TenantSession,
) -> Schedule:
    """Turned on again, its runs are those of whoever did that."""
    return await service.switch(session, principal, schedule_id, body.enabled)


@router.delete("/api/v1/schedules/{schedule_id}", status_code=204, dependencies=CHANGE)
async def delete_schedule(
    schedule_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    await service.delete(session, principal, schedule_id)
    return Response(status_code=204)
