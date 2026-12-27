"""Secrets go in and never come out.

There are two decryption paths -- secret_for and secret_named -- and both
return bytes to server-side callers. No DTO in this slice carries plaintext,
which is what makes "never returned by the API" checkable rather than
aspirational.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import credentials as repo
from plimsoll_api.security.secrets import credential_context, get_key_provider
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit
from plimsoll_contracts.credentials import CredentialCreate, CredentialKind
from plimsoll_contracts.errors import ErrorCode


async def create(session: AsyncSession, principal: AccessClaims, body: CredentialCreate) -> Any:
    ciphertext, key_ref = get_key_provider().encrypt(
        body.secret.encode(), credential_context(principal.organization_id, body.name)
    )
    try:
        row = await repo.insert(
            session,
            org_id=principal.organization_id,
            created_by=principal.user_id,
            name=body.name,
            kind=str(body.kind),
            ciphertext=ciphertext,
            key_ref=key_ref,
            allowed_host=body.host,
        )
    except IntegrityError as exc:
        raise PlimsollError(
            ErrorCode.CONFLICT, f"A credential named {body.name} already exists."
        ) from exc

    await audit.record(
        session,
        principal=principal,
        action="credential.created",
        entity_type="credential",
        entity_id=row.id,
        metadata={"kind": str(body.kind)},
    )
    return row


def reveal(material: Any) -> bytes:
    """Decrypt a row, checking it still belongs to the organisation and name it
    was stored under."""
    return get_key_provider().decrypt(
        material.ciphertext,
        material.key_ref,
        credential_context(material.organization_id, material.name),
    )


async def secret_for(session: AsyncSession, credential_id: uuid.UUID) -> bytes | None:
    material = await repo.secret_material(session, credential_id)
    return None if material is None else reveal(material)


async def secret_named(session: AsyncSession, name: str) -> bytes | None:
    material = await repo.by_name(session, name)
    return None if material is None else reveal(material)


async def variables(session: AsyncSession) -> dict[str, str]:
    """Name to value for every VARIABLE credential in the organisation.

    A third decryption path, and the same rule holds: the plaintext stays
    server-side. Preflight reads a value only to resolve a target host.
    """
    return {
        row.name: reveal(row).decode(errors="replace")
        for row in await repo.variable_material(session)
    }


async def bind_to_host(session: AsyncSession, credential_id: uuid.UUID, host: str) -> None:
    """A credential is good for one Git host.

    Attaching it to a repository somewhere else would send the secret there, so
    the first attachment settles the host and every later one must match.
    """
    allowed = await repo.claim_host(session, credential_id, host)
    if allowed is None:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "No such credential, or it is not a Git credential.",
            {"credentialId": str(credential_id)},
        )
    if allowed != host:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            f"This credential is for {allowed} and cannot be sent to {host}.",
            {"credentialId": str(credential_id), "allowedHost": allowed},
        )


async def bind_token_to_host(session: AsyncSession, credential_id: uuid.UUID, host: str) -> None:
    """The same for a token that an API is given, which a key for ssh is not."""
    row = await repo.get(session, credential_id)
    if row is not None and row.kind != CredentialKind.GIT_TOKEN:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "Results are reported with a Git token, and this credential is not one.",
            {"credentialId": str(credential_id)},
        )
    await bind_to_host(session, credential_id, host)


async def delete(session: AsyncSession, principal: AccessClaims, credential_id: uuid.UUID) -> None:
    if await repo.get(session, credential_id) is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such credential.")

    in_use = await repo.referencing_repos(session, credential_id)
    if in_use:
        raise PlimsollError(
            ErrorCode.RESOURCE_IN_USE,
            "This credential is still used by a script repository.",
            {"scriptRepos": in_use},
        )

    await repo.delete(session, credential_id)
    await audit.record(
        session,
        principal=principal,
        action="credential.deleted",
        entity_type="credential",
        entity_id=credential_id,
    )
