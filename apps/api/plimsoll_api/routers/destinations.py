"""Managing where results are sent."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.exc import IntegrityError

from plimsoll_api.config import get_settings
from plimsoll_api.db.session import session_for_org
from plimsoll_api.dependencies import CurrentPrincipal, TenantSession
from plimsoll_api.errors import PlimsollError
from plimsoll_api.exporting import influx
from plimsoll_api.repositories import destinations as repo
from plimsoll_api.security.permissions import Permission, requires
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.services import audit
from plimsoll_contracts.destinations import Destination, DestinationInput
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.pagination import Page

# Administrative, like a webhook: it is a copy of every result leaving here.
router = APIRouter(
    prefix="/api/v1/result-destinations",
    tags=["result destinations"],
    dependencies=[Depends(requires(Permission.ADMIN_SYSTEM))],
)


def token_context(organization_id: uuid.UUID, destination_id: uuid.UUID) -> bytes:
    """Binds a token to its row, so that one copied to another does not open."""
    return f"result-destination:{organization_id}:{destination_id}".encode()


def token_of(organization_id: uuid.UUID, row: Any) -> str | None:
    if row.token_ciphertext is None:
        return None
    return (
        get_key_provider()
        .decrypt(
            bytes(row.token_ciphertext), row.token_key_ref, token_context(organization_id, row.id)
        )
        .decode()
    )


def _response(row: Any) -> Destination:
    return Destination(
        id=row.id,
        name=row.name,
        kind=row.kind,
        url=row.url,
        has_token=row.token_ciphertext is not None,
        last_sent_at=row.last_sent_at,
        last_error=row.last_error,
        created_at=row.created_at,
    )


async def _try(url: str, token: str | None) -> None:
    """Writes one event, which is the only way to know that writing works."""
    line = influx.event_line(
        influx.RunTags("Plimsoll", "-", "-"),
        "Plimsoll",
        "Plimsoll can write here.",
        datetime.now(UTC),
    )
    allowed = get_settings().result_export_allow_private_addresses
    await influx.send(url, token, [line], allow_private=allowed)


@router.post("", response_model=Destination, status_code=201)
async def create_destination(body: DestinationInput, principal: CurrentPrincipal) -> Destination:
    """Refused unless a write to it works: one that is set up wrong is otherwise
    found out about after the test that mattered."""
    try:
        await _try(body.url, body.token)
    except influx.ExportFailed as exc:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc

    destination_id = uuid.uuid4()
    ciphertext, key_ref = None, None
    if body.token:
        ciphertext, key_ref = get_key_provider().encrypt(
            body.token.encode(), token_context(principal.organization_id, destination_id)
        )
    async with session_for_org(principal.organization_id) as session:
        try:
            row = await repo.insert(
                session,
                id=destination_id,
                organization_id=principal.organization_id,
                name=body.name,
                kind=body.kind,
                url=body.url,
                token_ciphertext=ciphertext,
                token_key_ref=key_ref,
                created_by=principal.user_id,
            )
        except IntegrityError as exc:
            raise PlimsollError(
                ErrorCode.CONFLICT, f"There is already a destination called {body.name}."
            ) from exc
        await audit.record(
            session,
            principal=principal,
            action="result_destination.created",
            entity_type="result_destination",
            entity_id=row.id,
            metadata={"name": body.name, "kind": body.kind, "url": body.url},
        )
    return _response(row)


@router.get("", response_model=Page[Destination])
async def list_destinations(session: TenantSession) -> Page[Destination]:
    return Page(items=[_response(row) for row in await repo.list_all(session)])


@router.post("/{destination_id}/test", response_model=Destination)
async def test_destination(destination_id: uuid.UUID, principal: CurrentPrincipal) -> Destination:
    """Tries it now, and says how it went in `lastError`. Not a failure of this
    request: it did what it was asked."""
    async with session_for_org(principal.organization_id) as session:
        row = await repo.get(session, destination_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such destination.")
    error = None
    try:
        await _try(row.url, token_of(principal.organization_id, row))
    except influx.ExportFailed as exc:
        error = str(exc)
    async with session_for_org(principal.organization_id) as session:
        await repo.record(session, destination_id, error)
        row = await repo.get(session, destination_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such destination.")
    return _response(row)


@router.delete("/{destination_id}", status_code=204)
async def delete_destination(
    destination_id: uuid.UUID, principal: CurrentPrincipal, session: TenantSession
) -> Response:
    if await repo.delete(session, destination_id):
        await audit.record(
            session,
            principal=principal,
            action="result_destination.deleted",
            entity_type="result_destination",
            entity_id=destination_id,
        )
    return Response(status_code=204)
