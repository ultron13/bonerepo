"""The dashboard's socket: one run's events, as they happen.

A user's socket, not an agent's. It carries an ordinary access token and is
checked against the ordinary permissions, which is what keeps the two token
families -- and the two trust boundaries -- apart.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.config import get_settings
from plimsoll_api.messaging import get_bus, live_channel
from plimsoll_api.repositories import runs as repo
from plimsoll_api.repositories import users
from plimsoll_api.security.permissions import Permission, permissions_in
from plimsoll_api.security.reach import session_for
from plimsoll_api.security.tokens import AccessClaims, TokenError, decode_access_token
from plimsoll_contracts.runs import TERMINAL_RUN_STATUSES

# How often the run's own status is re-read while a client is watching. The
# metrics arrive by announcement; this is what notices the run ending, which
# nothing announces.
STATUS_POLL_SECONDS = 2


# A browser cannot set a header on a WebSocket, and a token in the URL ends up in
# every access log between here and there. So it is the first thing sent.
AUTH_SECONDS = 10


def _origin_allowed(websocket: WebSocket) -> bool:
    """CORS does not apply to WebSockets, so the same rule is applied by hand.
    Something that is not a browser sends no Origin and has no cookie to steal."""
    origin = websocket.headers.get("origin")
    allowed = [item.strip() for item in get_settings().cors_origins.split(",")]
    return origin is None or origin in allowed


def _claims_from(raw: str) -> AccessClaims | None:
    try:
        return decode_access_token(raw)
    except TokenError:
        return None


async def _first_message(websocket: WebSocket) -> AccessClaims | None:
    try:
        async with asyncio.timeout(AUTH_SECONDS):
            message = await websocket.receive_json()
        return _claims_from(str(message["token"]))
    except (TimeoutError, ValueError, KeyError, TypeError, WebSocketDisconnect):
        return None


router = APIRouter()

# Nothing here for them, now or with another token.
NOT_THERE = 4404
# Their token says what is no longer so. A page answers with a new one and comes back.
ASK_AGAIN = 4401


async def _as_they_were(session: AsyncSession, claims: AccessClaims) -> int | None:
    """None, or the code to close with. A socket lives as long as its run, and what a
    token says of somebody was true when it was made."""
    person = await users.get_profile(session, claims.user_id) if claims.user_id else None
    if person is None or person.status != "ACTIVE":
        return NOT_THERE
    return None if person.org_role == claims.role else ASK_AGAIN


def _status_event(run_id: uuid.UUID, run: Any) -> str:
    return json.dumps(
        {
            "type": "run.status",
            "runId": str(run_id),
            "status": run.status,
            "slaResult": run.sla_result,
        }
    )


@router.websocket("/ws/runs/{run_id}")
async def run_events(websocket: WebSocket, run_id: uuid.UUID) -> None:
    if not _origin_allowed(websocket):
        await websocket.close(code=4403)
        return
    header = websocket.headers.get("authorization", "")
    claims = _claims_from(header.removeprefix("Bearer ")) if header else None
    if header and claims is None:
        # Refused before the upgrade, when there is already enough to refuse on.
        await websocket.close(code=4401)
        return
    await websocket.accept()
    if claims is None:
        claims = await _first_message(websocket)
    if claims is None:
        await websocket.close(code=4401)
        return

    async with session_for(claims) as session:
        changed = await _as_they_were(session, claims)
        held = await permissions_in(session, claims, "run_id", run_id)
        run = await repo.get(session, run_id)
    if changed is not None:
        await websocket.close(code=changed)
        return
    if run is None or held is None or Permission.TEST_READ not in held:
        # Asked of the run's project, as every route does: a guest holds nothing in the
        # organisation. Row-level security means another organisation's run reads as
        # absent rather than denied. Never 4401, which a page answers with a new token.
        await websocket.close(code=NOT_THERE)
        return
    await websocket.send_text(_status_event(run_id, run))
    if run.status in TERMINAL_RUN_STATUSES:
        await websocket.close(code=1000)
        return

    async def forward() -> None:
        async with get_bus().listen(live_channel(run_id)) as events:
            async for event in events:
                await websocket.send_text(json.dumps(event))

    ending = {"code": 1000}

    async def watch_status() -> None:
        """Announce the ending, which no publisher does."""
        last = run.status
        while last not in TERMINAL_RUN_STATUSES:
            await asyncio.sleep(STATUS_POLL_SECONDS)
            async with session_for(claims) as session:
                changed = await _as_they_were(session, claims)
                current = await repo.get(session, run_id)
            if changed is not None or current is None:
                # Gone, or no longer theirs to see.
                ending["code"] = changed or NOT_THERE
                return
            if current.status != last:
                last = current.status
                await websocket.send_text(_status_event(run_id, current))

    async def until_closed() -> None:
        # Nothing is expected from the client. Reading is how a closed tab is
        # noticed when there is nothing to send it.
        while True:
            await websocket.receive_text()

    # Whichever ends first ends the rest: the run, the client, or the broker.
    # Waiting on any one of them alone leaves a subscription open for a viewer
    # who left, or for a run that will never publish again.
    tasks = [asyncio.create_task(part()) for part in (forward, watch_status, until_closed)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    with contextlib.suppress(RuntimeError, WebSocketDisconnect):
        await websocket.close(code=ending["code"])
