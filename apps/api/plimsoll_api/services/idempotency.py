from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable

from pydantic import BaseModel

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.errors import PlimsollError
from plimsoll_api.repositories import idempotency as repo
from plimsoll_contracts.errors import ErrorCode


async def once[T: BaseModel](
    org_id: uuid.UUID,
    key: str | None,
    endpoint: str,
    request: str,
    model: type[T],
    action: Callable[[], Awaitable[T]],
) -> T:
    """Run the action the first time a key is seen, and answer with what it
    answered every time after. No key, no promise."""
    if key is None:
        return await action()

    request_hash = hashlib.sha256(request.encode()).hexdigest()
    async with session_for_org(org_id, EVERYTHING) as session:
        first = await repo.claim(session, org_id, key, endpoint, request_hash)
        earlier = None if first else await repo.find(session, key)
    if not first:
        if earlier is None or (
            earlier.status_code is None
            and (earlier.endpoint, earlier.request_hash) == (endpoint, request_hash)
        ):
            raise PlimsollError(
                ErrorCode.CONFLICT,
                "A request with this Idempotency-Key is still being handled. Retry shortly.",
                headers={"Retry-After": "2"},
            )
        if (earlier.endpoint, earlier.request_hash) != (endpoint, request_hash):
            raise PlimsollError(
                ErrorCode.IDEMPOTENCY_KEY_REUSED,
                "This Idempotency-Key was already used for a different request.",
            )
        return model.model_validate(earlier.response_body)

    try:
        answer = await action()
    except BaseException:
        async with session_for_org(org_id, EVERYTHING) as session:
            await repo.release(session, key)
        raise
    async with session_for_org(org_id, EVERYTHING) as session:
        await repo.complete(session, key, 201, answer.model_dump(mode="json", by_alias=True))
    return answer
