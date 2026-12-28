"""One row per window, however many times it arrives."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.messaging import Delivery
from plimsoll_contracts.metrics import encode_sketch, from_bytes, new_sketch, percentile
from plimsoll_worker.__main__ import _write_batch
from plimsoll_worker.metrics import merge_batch, unseen, windows_in, write

pytestmark = pytest.mark.integration

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000de")
# Recent, because rows past the retention period may be dropped at any moment.
WINDOW = datetime.now(UTC).replace(second=0, microsecond=0)


def _window(run_id: uuid.UUID, values: list[int], transaction: str = "Browse") -> dict[str, str]:
    sketch = new_sketch()
    for value in values:
        sketch.record_value(value)
    return {
        "runId": str(run_id),
        "organizationId": str(ORG),
        "ordinal": "0",
        "transaction": transaction,
        "windowStart": WINDOW.isoformat(),
        "count": str(len(values)),
        "errorCount": "0",
        "min": str(min(values)),
        "max": str(max(values)),
        "total": str(sum(values)),
        "sketch": encode_sketch(sketch),
    }


async def _stored(run_id: uuid.UUID) -> list[sa.Row[Any]]:
    async with session_for_org(ORG, EVERYTHING) as session:
        return list(
            (
                await session.execute(
                    sa.text("SELECT sketch, tags FROM performance_metrics WHERE run_id = :r"),
                    {"r": run_id},
                )
            ).all()
        )


async def test_two_batches_for_one_window_leave_one_row() -> None:
    """A second generator arriving in a later read must widen the window, not
    duplicate it."""
    run_id = uuid.uuid4()
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([_window(run_id, [100] * 10)]))
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([_window(run_id, [500] * 10)]))

    rows = await _stored(run_id)
    assert len(rows) == 1
    assert rows[0].tags["count"] == 20
    assert rows[0].tags["min"] == 100
    assert rows[0].tags["max"] == 500


async def test_the_stored_sketch_holds_both_contributions() -> None:
    """Replacing rather than merging would silently discard a generator."""
    run_id = uuid.uuid4()
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([_window(run_id, [100] * 1000)]))
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([_window(run_id, [5000] * 1000)]))

    merged = from_bytes((await _stored(run_id))[0].sketch)
    assert merged.get_total_count() == 2000
    # Half the samples took 5000ms, so the merged p95 is up there -- which it
    # would not be if the second write had replaced the first.
    assert percentile(merged, 95) >= 4900


async def test_separate_windows_are_still_separate_rows() -> None:
    run_id = uuid.uuid4()
    first = _window(run_id, [100])
    later = _window(run_id, [100])
    later["windowStart"] = (WINDOW + timedelta(seconds=5)).isoformat()
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([first]))
        await write(session, merge_batch([later]))

    assert len(await _stored(run_id)) == 2


async def test_a_frame_that_arrives_twice_is_counted_once() -> None:
    """Sent again by an agent that lost its connection before the answer, or
    read again after a worker died between writing and saying so."""
    run_id = uuid.uuid4()
    window = {**_window(run_id, [100] * 10), "receipt": f"{run_id}:0:1:0"}
    for delivery_id in ("1-0", "2-0"):
        async with session_for_org(ORG, EVERYTHING) as session:
            fresh = await unseen(session, ORG, [Delivery(delivery_id, "metrics", window)])
            await write(session, merge_batch(windows_in(fresh)))
    assert (await _stored(run_id))[0].tags["count"] == 10


async def test_one_unreadable_window_does_not_lose_the_others() -> None:
    run_id = uuid.uuid4()
    good, bad = _window(run_id, [100]), {**_window(run_id, [100]), "sketch": "not a sketch"}
    assert windows_in([bad, good, {"runId": "x"}]) == [good]


async def _deliver(messages: list[dict[str, str]]) -> list[Delivery]:
    return [
        Delivery(id=f"{uuid.uuid4()}", stream="metrics", payload=message) for message in messages
    ]


class _Bus:
    """Only what the ingestion path asks of one."""

    def __init__(self) -> None:
        self.acknowledged: list[str] = []

    async def acknowledge(self, stream: str, group: str, delivery: Delivery) -> None:
        self.acknowledged.append(delivery.id)

    async def announce(self, channel: str, payload: dict[str, str]) -> None:
        return None


async def test_workers_sharing_windows_lose_nothing() -> None:
    """Two workers read one stream, so the generators' halves of a window are in
    different hands at once. Each found no row and inserted one; the second was
    refused, and its whole batch was acknowledged as if it had been written."""
    run_ids = [uuid.uuid4() for _ in range(3)]

    async def batch(ordinal: int) -> list[Delivery]:
        # Not in the same order as the others, which is what makes a deadlock.
        messages = [
            _window(run_id, [100 + ordinal] * 5, transaction=f"T{index}")
            for run_id in run_ids[:: 1 if ordinal % 2 else -1]
            for index in range(10)[:: 1 if ordinal % 2 else -1]
        ]
        return await _deliver(messages)

    bus = _Bus()
    batches = [await batch(ordinal) for ordinal in range(8)]
    await asyncio.gather(*(_write_batch(bus, owned) for owned in batches))  # type: ignore[arg-type]

    assert len(bus.acknowledged) == 8 * 30
    for run_id in run_ids:
        rows = await _stored(run_id)
        assert len(rows) == 10
        assert [row.tags["count"] for row in rows] == [40] * 10


async def test_one_message_that_cannot_be_written_takes_nothing_with_it() -> None:
    innocent, guilty = uuid.uuid4(), uuid.uuid4()
    bad = _window(guilty, [100])
    bad["windowStart"] = "not a time"
    owned = await _deliver(
        [_window(innocent, [100], transaction=f"T{index}") for index in range(5)]
        + [bad, _window(guilty, [100], transaction="Fine")]
    )
    bus = _Bus()
    await _write_batch(bus, owned)  # type: ignore[arg-type]

    assert len(await _stored(innocent)) == 5
    assert len(await _stored(guilty)) == 1
    assert len(bus.acknowledged) == 7


async def test_a_name_too_long_for_the_database_is_shortened_and_kept() -> None:
    run_id = uuid.uuid4()
    long = "GET /search?q=" + "x" * 400
    owned = await _deliver([_window(run_id, [100], transaction=long + end) for end in "ab"])
    await _write_batch(_Bus(), owned)  # type: ignore[arg-type]

    # Alike for longer than the database looks, and still two transactions.
    assert len(await _stored(run_id)) == 2


async def test_users_are_known_by_generator_however_they_arrive() -> None:
    run_id = uuid.uuid4()
    first = {**_window(run_id, [100]), "users": "10"}
    second = {**first, "ordinal": "1", "users": "4"}
    again = {**first, "users": "12"}
    async with session_for_org(ORG, EVERYTHING) as session:
        await write(session, merge_batch([first, second]))
        await write(session, merge_batch([again, _window(run_id, [100])]))
    [row] = await _stored(run_id)
    assert row.tags["users"] == {"0": 12, "1": 4}
