"""Secrets go in and never come out.

Every way to open one ends in `reveal`, and every caller says which project it is for:
a secret of another project is not found, by its name or by its id. No DTO carries
plaintext, which is what makes "never returned by the API" checkable rather than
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
from plimsoll_api.services import audit, projects
from plimsoll_contracts.credentials import CredentialCreate, CredentialKind
from plimsoll_contracts.errors import ErrorCode


async def create(session: AsyncSession, principal: AccessClaims, body: CredentialCreate) -> Any:
    if body.project_id is not None:
        await projects.require(session, body.project_id)
    ciphertext, key_ref = get_key_provider().encrypt(
        body.secret.encode(),
        credential_context(principal.organization_id, body.name, body.project_id),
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
            project_id=body.project_id,
            host_keys=body.host_keys,
        )
    except IntegrityError as exc:
        raise PlimsollError(
            ErrorCode.CONFLICT,
            f"A credential named {body.name} already exists"
            + (" in this project." if body.project_id else "."),
        ) from exc

    await audit.record(
        session,
        principal=principal,
        action="credential.created",
        entity_type="credential",
        entity_id=row.id,
        metadata={
            "kind": str(body.kind),
            "projectId": str(body.project_id) if body.project_id else None,
        },
    )
    return row


def reveal(material: Any) -> bytes:
    """Decrypt a row, checking it still belongs to the organisation, project and name
    it was stored under."""
    return get_key_provider().decrypt(
        material.ciphertext,
        material.key_ref,
        credential_context(material.organization_id, material.name, material.project_id),
    )


async def secret_for(
    session: AsyncSession, credential_id: uuid.UUID, project_id: uuid.UUID
) -> bytes | None:
    material = await repo.usable(session, credential_id, project_id)
    return None if material is None else reveal(material)


async def variables(session: AsyncSession, project_id: uuid.UUID) -> dict[str, str]:
    """Name to value for every VARIABLE that a plan of this project may read.

    The plaintext stays server-side. Preflight reads a value only to resolve a
    target host.
    """
    return {
        row.name: reveal(row).decode(errors="replace")
        for row in await repo.variable_material(session, project_id)
    }


async def bind_to_host(
    session: AsyncSession,
    credential_id: uuid.UUID,
    host: str,
    project_id: uuid.UUID,
    *,
    for_results: bool = False,
) -> None:
    """A credential is good for one Git host, and for its own project if it has one.

    Attaching it to a repository somewhere else would send the secret there, so
    the first attachment settles the host and every later one must match.
    `for_results`: an API is given it, which takes a token and not a key for ssh.
    """
    found = await repo.usable(session, credential_id, project_id)
    if found is not None and for_results and found.kind != CredentialKind.GIT_TOKEN:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "Results are reported with a Git token, and this credential is not one.",
            {"credentialId": str(credential_id)},
        )
    if found is None or found.kind == CredentialKind.VARIABLE:
        # The same for one that is another project's: whoever asks may not see that.
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            "No such credential, or it is not a Git credential.",
            {"credentialId": str(credential_id)},
        )
    allowed = await repo.claim_host(session, credential_id, host)
    if allowed != host:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            f"This credential is for {allowed} and cannot be sent to {host}.",
            {"credentialId": str(credential_id), "allowedHost": allowed},
        )


async def forget_host_keys(
    session: AsyncSession, principal: AccessClaims, credential_id: uuid.UUID
) -> None:
    """For a Git host that has changed its keys: what it shows next is remembered."""
    if await repo.get(session, credential_id) is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such credential.")
    if await repo.forget_host_keys(session, credential_id):
        await audit.record(
            session,
            principal=principal,
            action="credential.host_keys_forgotten",
            entity_type="credential",
            entity_id=credential_id,
        )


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
