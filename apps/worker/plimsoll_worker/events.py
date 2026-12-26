"""Announcing what happened to a run, for whatever subscribed to it.

Separate from the audit trail. The trail records what a person or a key did; these
record what the system did on its own, which is what a pipeline waits for and a
dashboard reacts to. A run finishing is nobody's action.

Written in the transaction that ends the run, so that a run is never over without its
receivers being told, nor told about before it is.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.services import outgoing

RUN_COMPLETED = "run.completed"
RUN_FAILED = "run.failed"
RUN_SLA_BREACHED = "run.sla_breached"


async def announce_run(
    session: AsyncSession, *, org_id: uuid.UUID, run_id: uuid.UUID, event: str
) -> None:
    await outgoing.queue(session, org_id=org_id, event=event, entity_type="run", entity_id=run_id)
