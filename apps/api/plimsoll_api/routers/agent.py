"""The agent's outbound-only WebSocket.

Generators never accept inbound connections, which is what lets them run in a
locked-down network. Commands travel the other way down this same socket.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from plimsoll_api import storage
from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.messaging import ERRORS_KIND, METRICS_INGESTION, get_bus, run_channel
from plimsoll_api.repositories import runs as repo
from plimsoll_api.security.tokens import AgentClaims, TokenError, decode_agent_token
from plimsoll_api.services import credentials
from plimsoll_contracts import arrivals
from plimsoll_contracts.agent import (
    CHECKS_PLANS,
    COUNTS_PARENTS,
    SENDS_ARRIVALS,
    SHARES_DATA,
    Accepted,
    AgentState,
    ArtifactUrl,
    ArtifactUrlRequest,
    Command,
    CommandFrame,
    ErrorsFrame,
    Heartbeat,
    HeartbeatAck,
    MetricsFrame,
    Registered,
    StateReport,
)
from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.runs import GeneratorStatus, RunStatus

router = APIRouter()

MAX_REASON = 2000
TOO_OLD = "This generator image is too old to {what}. Point the pool at the image of this version."

logger = logging.getLogger(__name__)

COMMAND_FOR_STATUS = {
    RunStatus.QUEUED: Command.WAIT,
    RunStatus.ALLOCATING: Command.WAIT,
    RunStatus.STARTING: Command.WAIT,
    RunStatus.RUNNING: Command.START,
    RunStatus.STOPPING: Command.STOP,
    RunStatus.COMPLETED: Command.STOP,
    RunStatus.FAILED: Command.CANCEL,
    RunStatus.CANCELLED: Command.CANCEL,
}


def _claims(websocket: WebSocket, run_id: uuid.UUID) -> AgentClaims | None:
    header = websocket.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        return None
    try:
        claims = decode_agent_token(header.removeprefix("Bearer "))
    except TokenError:
        return None
    # The token names its run. A token for another run is not a token for this
    # one, however valid its signature.
    return claims if claims.run_id == run_id else None


def _command_for(status: str, generator_status: str | None = None) -> Command:
    if generator_status == GeneratorStatus.LOST:
        # Given up on, and its load already written off. Alive after all, it
        # must not go on sending traffic nobody is counting.
        return Command.CANCEL
    return COMMAND_FOR_STATUS.get(RunStatus(status), Command.WAIT)


def _receipt(claims: AgentClaims, sequence: int | None, index: int) -> str:
    """Names one item of one frame from one generator, so that a frame sent
    again after a reconnection is recognised as the same one. Built from the
    token's claims: an agent cannot use up another's."""
    if sequence is None:
        return ""
    return f"{claims.run_id}:{claims.ordinal}:{sequence}:{index}"


async def _desired(claims: AgentClaims) -> tuple[str, Command]:
    async with session_for_org(claims.organization_id, EVERYTHING) as session:
        run = await repo.get(session, claims.run_id)
        generators = await repo.generators_for(session, claims.run_id)
    if run is None:
        return RunStatus.CANCELLED, Command.CANCEL
    mine = next((g.status for g in generators if g.ordinal == claims.ordinal), None)
    return run.status, _command_for(run.status, mine)


@router.websocket("/api/v1/agent/runs/{run_id}")
async def agent_channel(websocket: WebSocket, run_id: uuid.UUID) -> None:
    claims = _claims(websocket, run_id)
    if claims is None:
        # Refused before the upgrade: an unauthenticated socket never opens.
        await websocket.close(code=4401)
        return
    await websocket.accept()

    pushes: asyncio.Task[None] | None = None
    try:
        while True:
            raw = await websocket.receive_json()
            kind = raw.get("type")

            if kind == "register":
                # The frame's own ordinal is not read: the token says which
                # generator this is, and the token is the only authority here.
                async with session_for_org(claims.organization_id, EVERYTHING) as session:
                    await repo.register_generator(session, claims.run_id, claims.ordinal)
                    run = await repo.get(session, claims.run_id)
                    generators = await repo.generators_for(session, claims.run_id)
                if run is None:
                    await websocket.close(code=4404)
                    return
                mine = next(g for g in generators if g.ordinal == claims.ordinal)
                snapshot = run.configuration_snapshot
                workload = snapshot["workload"]
                plan = snapshot["plans"][0]
                shared_out = plan.get("sharedOut") or []
                stages = [
                    ArrivalStage.model_validate(stage) for stage in workload.get("arrivals") or []
                ]
                supports = raw.get("supports") or []
                lacks = None
                if shared_out and SHARES_DATA not in supports:
                    # It would read the whole file and say nothing.
                    lacks = TOO_OLD.format(what="share out data files")
                elif stages and SENDS_ARRIVALS not in supports:
                    lacks = TOO_OLD.format(what="send a rate of new users")
                elif snapshot.get("check") and CHECKS_PLANS not in supports:
                    # It would send the plan's own load.
                    lacks = TOO_OLD.format(what="check a plan")
                elif plan.get("parentTransactions") and COUNTS_PARENTS not in supports:
                    # It would leave them out of the results, with whatever fails in them.
                    lacks = TOO_OLD.format(
                        what='count a transaction that "generates parent sample"'
                    )
                if lacks:
                    async with session_for_org(claims.organization_id, EVERYTHING) as session:
                        await repo.report_from_agent(
                            session,
                            claims.run_id,
                            claims.ordinal,
                            AgentState.FAILED,
                            lacks,
                        )
                    await websocket.close(code=4404)
                    return
                # Decrypted here and held only as long as the frame takes to
                # send. The agent keeps them in memory and never writes them.
                async with session_for_org(claims.organization_id, EVERYTHING) as session:
                    stored = await credentials.variables(session, run.project_id)
                # Only what this plan reads. Runs created before that was recorded
                # still get everything.
                wanted = plan.get("variables")
                resolved = {
                    name: value
                    for name, value in stored.items()
                    if wanted is None or name in wanted
                }
                bundle_url = await asyncio.to_thread(
                    storage.presign_get,
                    storage.bundle_key(claims.run_id),
                    seconds=int(workload["durationSeconds"]) + 600,
                )
                total_users = sum(g.assigned_users for g in generators)
                await websocket.send_text(
                    Registered(
                        desired_state=run.status,
                        command=_command_for(run.status, mine.status),
                        assigned_users=mine.assigned_users,
                        duration_seconds=workload["durationSeconds"],
                        ramp_up_seconds=workload["rampUpSeconds"],
                        plan_path=plan["planPath"],
                        # Signed per registration rather than stored: a
                        # presigned URL expires and configuration does not.
                        bundle_url=bundle_url,
                        bundle_sha256=snapshot.get("bundleSha256", ""),
                        allowlist=snapshot.get("allowlist", []),
                        allowed_elements=snapshot.get("allowedElements", []),
                        variables=resolved,
                        shared_out=shared_out,
                        generators=len(generators),
                        first_user=sum(
                            g.assigned_users for g in generators if g.ordinal < claims.ordinal
                        ),
                        total_users=total_users,
                        arrivals=arrivals.part(stages, mine.assigned_users / total_users),
                        check=bool(snapshot.get("check")),
                        server_time=time.time(),
                    ).model_dump_json(by_alias=True)
                )
                if pushes is None:
                    pushes = asyncio.create_task(_push_commands(websocket, claims))

            elif kind == "heartbeat":
                beat = Heartbeat.model_validate(raw)
                async with session_for_org(claims.organization_id, EVERYTHING) as session:
                    await repo.touch_heartbeat(session, claims.run_id, claims.ordinal)
                desired, command = await _desired(claims)
                await websocket.send_text(
                    HeartbeatAck(
                        desired_state=desired,
                        command=command,
                        sent=beat.sent,
                        server_time=time.time(),
                    ).model_dump_json(by_alias=True)
                )

            elif kind == "metrics":
                frame = MetricsFrame.model_validate(raw)
                for index, window in enumerate(frame.windows):
                    # The run and the organisation come from the token, never
                    # from the payload: an agent is outside the trust boundary,
                    # and a tenant identifier it supplied would be an
                    # authorisation bypass on the metrics table.
                    await get_bus().publish(
                        METRICS_INGESTION,
                        {
                            **window,
                            "receipt": _receipt(claims, frame.seq, index),
                            "runId": str(claims.run_id),
                            "ordinal": str(claims.ordinal),
                            "organizationId": str(claims.organization_id),
                        },
                    )
                await websocket.send_text(Accepted(seq=frame.seq).model_dump_json())

            elif kind == "errors":
                faults = ErrorsFrame.model_validate(raw)
                for index, group in enumerate(faults.groups):
                    await get_bus().publish(
                        METRICS_INGESTION,
                        {
                            **group,
                            "kind": ERRORS_KIND,
                            "receipt": _receipt(claims, faults.seq, index),
                            "runId": str(claims.run_id),
                            "organizationId": str(claims.organization_id),
                        },
                    )
                await websocket.send_text(Accepted(seq=faults.seq).model_dump_json())

            elif kind == "artifact_url_request":
                request = ArtifactUrlRequest.model_validate(raw)
                try:
                    # Built from the token's own run and ordinal, never from
                    # anything the agent sends: an agent cannot write into
                    # another run's prefix, or another generator's.
                    key = storage.artifact_key(claims.run_id, claims.ordinal, request.name)
                except ValueError:
                    # The agent names the artifact; the control plane decides
                    # where it lands, and refuses a name that tries to choose.
                    await websocket.send_text(Accepted().model_dump_json())
                    continue
                # Off the loop: signing for an identity can mean asking the cloud for
                # something to sign with.
                upload = await asyncio.to_thread(storage.presign_put, key)
                await websocket.send_text(
                    ArtifactUrl(
                        name=request.name, url=upload.url, headers=upload.headers
                    ).model_dump_json(by_alias=True)
                )

            elif kind == "state":
                report = StateReport.model_validate(raw)
                async with session_for_org(claims.organization_id, EVERYTHING) as session:
                    await repo.report_from_agent(
                        session,
                        claims.run_id,
                        claims.ordinal,
                        report.state,
                        (report.reason or "")[:MAX_REASON] or None,
                        samples=report.samples,
                        health=report.health,
                    )
                await websocket.send_text(Accepted(seq=report.seq).model_dump_json())

    except (ValidationError, ValueError):
        # A frame this side cannot read. The agent is outside the trust
        # boundary, so its nonsense closes its own socket and nothing else.
        logger.warning("generator %s of run %s sent a bad frame", claims.ordinal, run_id)
        with contextlib.suppress(RuntimeError):
            await websocket.close(code=1008)
    except WebSocketDisconnect:
        # A disconnect is not a failure. The generator is judged by its
        # heartbeat, so silence is what marks it lost, not a closed socket.
        pass
    finally:
        if pushes is not None:
            pushes.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pushes


async def _push_commands(websocket: WebSocket, claims: AgentClaims) -> None:
    """Announcements are a nudge, not the truth.

    The heartbeat acknowledgement carries the desired state too, so a push that
    never arrives costs one interval rather than the run.
    """
    async with get_bus().listen(run_channel(claims.run_id)) as messages:
        async for message in messages:
            await websocket.send_text(
                CommandFrame(command=Command(message["command"])).model_dump_json()
            )
