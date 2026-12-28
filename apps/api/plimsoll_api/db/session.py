from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from plimsoll_api.config import get_settings
from plimsoll_api.db.reach import EVERYTHING, Reach


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(
        get_settings().database_url, pool_pre_ping=True, hide_parameters=True
    )


@lru_cache
def _session_factory() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def bind_session_to_org(session: AsyncSession, org_id: uuid.UUID) -> None:
    """Scope an already-open transaction to an organisation.

    Login opens anonymously -- it cannot know the organisation until it has
    resolved the user -- and then has to write a refresh-token family, which is
    policy-protected. Binding mid-transaction is how the principal it just
    established takes effect.
    """
    await session.execute(
        text("SELECT set_config('app.current_org_id', :org, true)"),
        {"org": str(org_id)},
    )


@asynccontextmanager
async def session_for_org(org_id: uuid.UUID | None, reach: Reach) -> AsyncIterator[AsyncSession]:
    """One transaction per request, with the tenant setting applied inside it.

    `reach` has no default on purpose. Whoever forgets it is told by the type checker,
    and not by somebody who saw a project that was not theirs.

    set_config(..., true) is transaction-local, so a pooled connection cannot
    carry the value into the next request. It is used in preference to
    SET LOCAL because SET does not accept bind parameters.
    """
    async with _session_factory()() as session, session.begin():
        await session.execute(
            text(
                "SELECT set_config('app.reach', :reach, true), "
                "       set_config('app.current_org_id', :org, true)"
            ),
            {"reach": reach.setting, "org": "" if org_id is None else str(org_id)},
        )
        yield session


@asynccontextmanager
async def whole_organization(session: AsyncSession) -> AsyncIterator[None]:
    """See every project for a moment, to count what is counted for all of them.

    What a person cannot see still uses up the organisation's ceiling and a pool's
    places. Counted without it, the last place would be given twice. Only for a number
    that says nothing of whose it is.
    """
    before = await session.scalar(text("SELECT current_setting('app.reach', true)"))
    setting = text("SELECT set_config('app.reach', :reach, true)")
    await session.execute(setting, {"reach": EVERYTHING.setting})
    try:
        yield
    finally:
        # Not possible after a failed statement, and not needed: the transaction is over.
        with suppress(DBAPIError):
            await session.execute(setting, {"reach": before or ""})
