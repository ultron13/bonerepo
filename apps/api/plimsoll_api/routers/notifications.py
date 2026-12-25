"""Where people are told how a run ended."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.exc import IntegrityError

from plimsoll_api.config import get_settings
from plimsoll_api.db.session import session_for_org
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.errors import PlimsollError
from plimsoll_api.notifying import send as sending
from plimsoll_api.notifying.message import Message
from plimsoll_api.repositories import notifications as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.services import audit, projects
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.notifications import Channel, ChannelInput, ChannelKind, recipients
from plimsoll_contracts.pagination import Page

router = APIRouter(
    prefix="/api/v1/notification-channels",
    tags=["notifications"],
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)


def target_context(organization_id: uuid.UUID, channel_id: uuid.UUID) -> bytes:
    """Binds an address to its row, so that one copied to another does not open."""
    return f"notification-channel:{organization_id}:{channel_id}".encode()


def target_of(row: Any) -> str:
    return (
        get_key_provider()
        .decrypt(
            bytes(row.target_ciphertext),
            row.target_key_ref,
            target_context(row.organization_id, row.id),
        )
        .decode()
    )


def _shown(body: ChannelInput) -> str:
    if body.kind is ChannelKind.EMAIL:
        first, *others = recipients(body.target)
        return f"{first} and {len(others)} more" if others else first
    return "A Slack channel" if body.kind is ChannelKind.SLACK else "A Teams channel"


def _response(row: Any) -> Channel:
    return Channel(
        id=row.id,
        name=row.name,
        kind=row.kind,
        shown=row.shown,
        project_id=row.project_id,
        tell=row.tell,
        last_sent_at=row.last_sent_at,
        last_error=row.last_error,
        created_at=row.created_at,
    )


async def _try(kind: ChannelKind, target: str) -> None:
    link = get_settings().public_web_url.rstrip("/")
    await sending.send(
        kind,
        target,
        Message("Plimsoll can write here", f"You will hear here how tests ended.\n{link}", False),
    )


@router.post("", response_model=Channel, status_code=201)
async def create_channel(body: ChannelInput, principal: CurrentPrincipal) -> Channel:
    """Refused unless a first message arrives: one that is set up wrong is otherwise
    found out about after the night that mattered."""
    if body.project_id is not None:
        async with session_for_org(principal.organization_id) as session:
            await projects.require(session, body.project_id)
    try:
        await _try(body.kind, body.target)
    except sending.NotSent as exc:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc

    channel_id = uuid.uuid4()
    ciphertext, key_ref = get_key_provider().encrypt(
        body.target.strip().encode(), target_context(principal.organization_id, channel_id)
    )
    async with session_for_org(principal.organization_id) as session:
        try:
            row = await repo.insert(
                session,
                id=channel_id,
                organization_id=principal.organization_id,
                project_id=body.project_id,
                name=body.name,
                kind=str(body.kind),
                tell=str(body.tell),
                shown=_shown(body)[:255],
                target_ciphertext=ciphertext,
                target_key_ref=key_ref,
                created_by=principal.user_id,
            )
        except IntegrityError as exc:
            raise PlimsollError(
                ErrorCode.CONFLICT, f"There is already a channel called {body.name}."
            ) from exc
        await audit.record(
            session,
            principal=principal,
            action="notification_channel.created",
            entity_type="notification_channel",
            entity_id=row.id,
            metadata={"name": body.name, "kind": str(body.kind), "tell": str(body.tell)},
        )
    return _response(row)


@router.get("", response_model=Page[Channel])
async def list_channels(session: TenantSession) -> Page[Channel]:
    return Page(items=[_response(row) for row in await repo.list_all(session)])


@router.post("/{channel_id}/test", response_model=Channel)
async def test_channel(channel_id: uuid.UUID, principal: CurrentPrincipal) -> Channel:
    """Sends a message now, and says how it went in `lastError`."""
    async with session_for_org(principal.organization_id) as session:
        row = await repo.get(session, channel_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such channel.")
    error = None
    try:
        await _try(ChannelKind(row.kind), target_of(row))
    except sending.NotSent as exc:
        error = str(exc)
    async with session_for_org(principal.organization_id) as session:
        await repo.record(session, channel_id, error)
        row = await repo.get(session, channel_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such channel.")
    return _response(row)


@router.delete("/{channel_id}", status_code=204)
async def delete_channel(
    channel_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    if await repo.delete(session, channel_id):
        await audit.record(
            session,
            principal=principal,
            action="notification_channel.deleted",
            entity_type="notification_channel",
            entity_id=channel_id,
        )
    return Response(status_code=204)
