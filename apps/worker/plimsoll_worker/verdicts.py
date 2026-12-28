"""Telling a commit how its run goes, on a loop of its own: a Git host that is slow or
gone delays nothing but this."""

from __future__ import annotations

import logging
import uuid

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, NOTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.git.github import NotTold, said_of, tell
from plimsoll_api.repositories import verdicts as repo
from plimsoll_api.services import credentials

logger = logging.getLogger("plimsoll.worker")

AT_ONCE = 20
# A minute, four, nine and sixteen apart: half an hour in all.
ATTEMPTS = 5


async def tell_due() -> int:
    async with session_for_org(None, NOTHING) as session:
        claimed = await repo.claim(session, limit=AT_ONCE, attempts=ATTEMPTS)
    for item in claimed:
        try:
            await _tell(item.organization_id, item.run_id, item.attempts)
        except Exception:
            # Somebody else's commit is not held up by this one, which is tried again.
            logger.exception("telling the commit of run %s failed", item.run_id)
    return len(claimed)


async def _tell(org_id: uuid.UUID, run_id: uuid.UUID, attempt: int) -> None:
    async with session_for_org(org_id, EVERYTHING) as session:
        run = await repo.to_tell(session, run_id)
        if run is None:
            return
        secret = (
            await credentials.secret_for(session, run.verdict_credential_id, run.repo_project_id)
            if run.verdict_credential_id
            else None
        )
        if secret is None or run.superseded:
            await repo.finish(session, run_id)
            return
    error = None
    try:
        await tell(
            run.repo_url,
            secret,
            run.commit_sha,
            context=run.context,
            said=said_of(run),
            link=f"{get_settings().public_web_url.rstrip('/')}/runs/{run_id}",
        )
    except NotTold as exc:
        error = str(exc)
        logger.warning("the commit of run %s was not told: %s", run_id, exc)
    async with session_for_org(org_id, EVERYTHING) as session:
        await repo.record(session, run.script_repo_id, error)
        if run.ended_at is None:
            if error is None:
                await repo.announced(session, run_id)
        elif error is None or attempt >= ATTEMPTS:
            await repo.finish(session, run_id)
