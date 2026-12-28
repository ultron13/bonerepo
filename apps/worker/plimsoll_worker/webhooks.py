"""Delivering events to the places an organisation asked for them.

In the worker rather than the API, because delivery is somebody else's server
answering at somebody else's pace, and nothing about that belongs on the path
of a request that has already succeeded.

Three things here are worth stating.

**The address is re-checked at delivery, and the connection goes to the
address rather than the name.** A subscription was checked when it was
created, and DNS is free to answer differently since -- a name that was public
then and private now is exactly how a webhook becomes a way to read this
deployment's own network. Checking again and then connecting by name would
still leave the gap between the two, so the checked address is what is
connected to, with the hostname carried in the Host header and in TLS.

**An event waits until its receiver has it.** They go in order, one at a time,
and the first that does not arrive holds the rest: a receiver that is away is
asked once in a while and misses nothing.

**A receiver that stays away is suspended.** After three days nobody is
looking after it, and what waits for it would otherwise only grow.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.observability import WEBHOOK_ATTEMPTS
from plimsoll_api.repositories import webhooks as repo
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.security.webhooks import (
    DELIVERY_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    NotResolved,
    WebhookRefused,
    address_url,
    resolved_targets,
    sign,
)
from plimsoll_api.services import audit

logger = logging.getLogger("plimsoll.worker")

AT_ONCE = 20
TIMEOUT_SECONDS = 10.0
BATCH = 100
# How long one receiver is worked on, and for how long it is nobody else's: the last
# attempt may begin at the end of the first and still has to be over within the second.
WORK_SECONDS = 30
HOLD_SECONDS = 90
GIVE_UP_SECONDS = 3 * 24 * 3600
SOONEST_SECONDS, LATEST_SECONDS = 5, 300
# The receiver read this event and does not want it. Asking again will not change that,
# and it must not hold up the ones behind it. Every other answer is about the receiver:
# a key that ran out or a path that moved is for somebody to mend, and the events wait.
UNWANTED = frozenset({400, 413, 415, 422})
GONE = 410


class Unreachable(Exception):
    """Not now. Says why, for whoever looks at the subscription."""


async def deliver_due(working: set[asyncio.Task[None]]) -> int:
    """Takes the receivers something waits for, and does not wait for them."""
    if (room := AT_ONCE - len(working)) <= 0:
        return 0
    async with session_for_org(None, NOTHING) as session:
        claimed = await repo.claim(session, limit=room, hold_seconds=HOLD_SECONDS)

    async def one(item: Any) -> None:
        try:
            await deliver_waiting(item.organization_id, item.id)
        except Exception:
            # Held for a while, and then anybody's again.
            logger.exception("webhook %s could not be worked on", item.id)

    for item in claimed:
        task = asyncio.create_task(one(item))
        working.add(task)
        task.add_done_callback(working.discard)
    return len(claimed)


def next_try(failing_for: float) -> float:
    """Seconds. Half as long again as it has been away, and never over five minutes, so
    that one which comes back is soon caught up."""
    return min(max(failing_for / 2, SOONEST_SECONDS), LATEST_SECONDS)


async def deliver_waiting(org_id: uuid.UUID, webhook_id: uuid.UUID) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        receiver = await repo.receiver(session, webhook_id)
        if receiver is None:
            return
        events = await repo.waiting(session, webhook_id, limit=BATCH)
    secret = get_key_provider().decrypt(bytes(receiver.secret_ciphertext), receiver.key_ref)

    stop_at = time.monotonic() + WORK_SECONDS
    unwanted: str | None = None
    try:
        address = await _address(receiver.url)
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            for event in events:
                status = await _send(client, receiver.url, address, secret, event)
                if status == GONE:
                    raise WebhookRefused("The receiver says that it is gone for good (410).")
                if status in UNWANTED:
                    unwanted = f"It did not want an event, and answered {status}."
                    logger.warning("webhook %s answered %s to an event", webhook_id, status)
                elif not 200 <= status < 300:
                    raise Unreachable(f"It answered {status}.")
                WEBHOOK_ATTEMPTS.labels(
                    outcome="unwanted" if status in UNWANTED else "delivered"
                ).inc()
                async with session_for_org(org_id, EVERYTHING) as session:
                    await repo.done(session, webhook_id, event.id)
                if time.monotonic() > stop_at:
                    break
    except Unreachable as exc:
        WEBHOOK_ATTEMPTS.labels(outcome="unreachable").inc()
        since = receiver.failing_since
        away = (datetime.now(UTC) - since).total_seconds() if since else 0.0
        if away >= GIVE_UP_SECONDS:
            await _suspend(org_id, webhook_id, f"It was away for three days. {exc}")
            return
        logger.info("webhook %s: %s", webhook_id, exc)
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.try_later(session, webhook_id, seconds=next_try(away), error=str(exc))
    except WebhookRefused as exc:
        # It was acceptable when it was created and is not now: something changed
        # about where this points.
        await _suspend(org_id, webhook_id, str(exc))
    else:
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.answered(session, webhook_id, unwanted)


async def _address(url: str) -> str:
    try:
        # Off the loop: every other loop of this worker shares it, and a name
        # server may take its time.
        found = await asyncio.to_thread(
            resolved_targets, url, allow_private=get_settings().webhook_allow_private_addresses
        )
    except NotResolved as exc:
        raise Unreachable(str(exc)) from exc
    return found[0]


async def _send(
    client: httpx.AsyncClient, url: str, address: str, secret: bytes, event: Any
) -> int:
    parsed = urlparse(url)
    body = event.body.encode()
    # Signed anew each time. A receiver refuses a signature older than five minutes,
    # and this may have waited for a day.
    signature, stamp = sign(secret, body)
    try:
        # Connect to the address that was checked; tell the server, and TLS, the
        # name it is meant to be.
        response = await client.post(
            address_url(address, url),
            content=body,
            headers={
                "host": parsed.netloc,
                "content-type": "application/json",
                SIGNATURE_HEADER: signature,
                TIMESTAMP_HEADER: stamp,
                DELIVERY_HEADER: str(event.id),
            },
            extensions={"sni_hostname": parsed.hostname},
        )
    except httpx.HTTPError as exc:
        # The kind of failure and not its words, which may hold the URL.
        raise Unreachable(f"It could not be reached ({type(exc).__name__}).") from exc
    return int(response.status_code)


async def _suspend(org_id: uuid.UUID, webhook_id: uuid.UUID, reason: str) -> None:
    WEBHOOK_ATTEMPTS.labels(outcome="suspended").inc()
    logger.warning("webhook %s is suspended: %s", webhook_id, reason)
    async with session_for_org(org_id, EVERYTHING) as session:
        await repo.suspend(session, webhook_id, reason)
        await audit.record_unattributed(
            session,
            org_id=org_id,
            action="webhook.suspended",
            entity_type="webhook",
            entity_id=webhook_id,
        )
