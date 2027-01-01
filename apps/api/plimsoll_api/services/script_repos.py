from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.git import github
from plimsoll_api.git.client import GitAccess, repository_host
from plimsoll_api.repositories import credentials as credentials_repo
from plimsoll_api.repositories import script_repos as repo
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import audit, credentials
from plimsoll_api.services import projects as projects_service
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.scripts import ScriptRepoCreate, ScriptRepoUpdate

UPDATABLE = {"name", "plan_path", "default_ref", "credential_id", "verdict_credential_id"}


async def _may_report(
    session: AsyncSession, credential_id: uuid.UUID, repo_url: str, project_id: uuid.UUID
) -> None:
    try:
        github.api_of(repo_url)
    except github.NotTold as exc:
        raise PlimsollError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc
    await credentials.bind_to_host(
        session, credential_id, repository_host(repo_url), project_id, for_results=True
    )


async def create(
    session: AsyncSession,
    principal: AccessClaims,
    project_id: uuid.UUID,
    body: ScriptRepoCreate,
) -> Any:
    # A project in another organisation is invisible, so this 404s before the
    # repository is written against an identifier the caller cannot see.
    await projects_service.require(session, project_id)
    if body.credential_id is not None:
        await credentials.bind_to_host(
            session, body.credential_id, repository_host(body.repo_url), project_id
        )
    if body.verdict_credential_id is not None:
        await _may_report(session, body.verdict_credential_id, body.repo_url, project_id)

    row = await repo.insert(
        session,
        org_id=principal.organization_id,
        project_id=project_id,
        created_by=principal.user_id,
        name=body.name,
        repo_url=body.repo_url,
        plan_path=body.plan_path,
        default_ref=body.default_ref,
        credential_id=body.credential_id,
        verdict_credential_id=body.verdict_credential_id,
    )
    await audit.record(
        session,
        principal=principal,
        action="script_repo.created",
        entity_type="script_repo",
        entity_id=row.id,
        metadata={"repoUrl": body.repo_url, "planPath": body.plan_path},
    )
    return row


async def require(session: AsyncSession, repo_id: uuid.UUID) -> Any:
    row = await repo.get(session, repo_id)
    if row is None:
        raise PlimsollError(ErrorCode.NOT_FOUND, "No such script repository.")
    return row


async def update(
    session: AsyncSession,
    principal: AccessClaims,
    repo_id: uuid.UUID,
    body: ScriptRepoUpdate,
) -> Any:
    current = await require(session, repo_id)
    changes = {
        column: value
        for column, value in body.model_dump(exclude_unset=True).items()
        if column in UPDATABLE
    }
    if not changes:
        return current
    if changes.get("credential_id") is not None:
        await credentials.bind_to_host(
            session,
            changes["credential_id"],
            repository_host(current.repo_url),
            current.project_id,
        )

    if "verdict_credential_id" in changes:
        if changes["verdict_credential_id"] is not None:
            await _may_report(
                session, changes["verdict_credential_id"], current.repo_url, current.project_id
            )
        # It was said of the token before this one.
        changes["verdict_error"] = None

    row = await repo.update(session, repo_id, changes)
    await audit.record(
        session,
        principal=principal,
        action="script_repo.updated",
        entity_type="script_repo",
        entity_id=repo_id,
        metadata={"fields": sorted(changes.keys() & UPDATABLE)},
    )
    return row


async def archive(session: AsyncSession, principal: AccessClaims, repo_id: uuid.UUID) -> None:
    await require(session, repo_id)
    if await repo.archive(session, repo_id):
        await audit.record(
            session,
            principal=principal,
            action="script_repo.deleted",
            entity_type="script_repo",
            entity_id=repo_id,
        )


async def access_for(session: AsyncSession, row: Any) -> GitAccess:
    """The one place a credential is decrypted for Git.

    Callers hold the result only as long as the operation takes, and it never
    reaches a DTO.
    """
    if row.credential_id is None:
        return GitAccess(url=row.repo_url, owner=row.organization_id)

    material = await credentials_repo.usable(session, row.credential_id, row.project_id)
    if material is None:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED, "The repository's credential no longer exists."
        )
    host = repository_host(row.repo_url)
    if material.allowed_host is None:
        await credentials.bind_to_host(session, row.credential_id, host, row.project_id)
    elif material.allowed_host != host:
        raise PlimsollError(
            ErrorCode.VALIDATION_FAILED,
            f"The repository's credential is for {material.allowed_host}, not {host}.",
        )

    async def remember(keys: list[str]) -> list[str]:
        async with session_for_org(material.organization_id, EVERYTHING) as later:
            return await credentials_repo.keep_host_keys(later, row.credential_id, keys) or keys

    return GitAccess(
        url=row.repo_url,
        owner=row.organization_id,
        kind=material.kind,
        secret=credentials.reveal(material),
        host_keys=tuple(material.host_keys or ()),
        remember=remember,
    )
