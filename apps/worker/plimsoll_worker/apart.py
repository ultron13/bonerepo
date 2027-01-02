"""Work that waits for somebody else's server, each piece in a task of its own.

Taken by a loop that does not wait for it. One server that hangs then keeps a place,
and neither the loop nor what is meant for anybody else.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger("plimsoll.worker")

Working = set[asyncio.Task[None]]


def begin(working: Working, work: Coroutine[Any, Any, None], what: str) -> None:
    """`what` names it, in the log and for whoever counts what is under way."""

    async def one() -> None:
        try:
            await work
        except Exception:
            # It was claimed for a while, and is anybody's again after that.
            logger.exception("%s failed", what)

    task = asyncio.create_task(one(), name=what)
    working.add(task)
    task.add_done_callback(working.discard)


def under_way(working: Working, beginning: str) -> int:
    return sum(task.get_name().startswith(beginning) for task in working)
