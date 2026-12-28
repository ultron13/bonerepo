"""A receiver that is away misses nothing, and everything arrives once and in order."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import webhooks as repo
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.security.webhooks import (
    DELIVERY_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    NotResolved,
    WebhookRefused,
    verify,
)
from plimsoll_api.services import outgoing
from plimsoll_worker import webhooks

pytestmark = pytest.mark.integration

OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)
SECRET = b"a-shared-secret"
URL = "https://siem.example.com/hooks"


class Feed:
    """One organisation with one receiver. The stack has a worker of its own, which is
    kept off this one by never letting it be due."""

    def __init__(self) -> None:
        self.org, self.id = uuid.uuid4(), uuid.uuid4()
        self.engine = sa.create_engine(OWNER_URL)
        # What it answers, one by one, and then always the last. An exception is raised.
        self.answers: list[int | Exception] = [200]
        self.asked: list[httpx.Request] = []

    def do(self, statement: str, **values: Any) -> Any:
        with self.engine.begin() as connection:
            connection.execute(
                sa.text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(self.org)}
            )
            done = connection.execute(
                sa.text(statement), {"org": self.org, "id": self.id, **values}
            )
            return done.first() if done.returns_rows else None

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        said = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(said, Exception):
            raise said
        return httpx.Response(said)

    async def happens(self, *names: str) -> None:
        for name in names:
            async with session_for_org(self.org, EVERYTHING) as session:
                await outgoing.queue(session, org_id=self.org, event=f"audit.{name}")

    async def work(self) -> Any:
        """One go, and what is known of it after."""
        await webhooks.deliver_waiting(self.org, self.id)
        row = self.do(
            "SELECT status, last_error, failing_since, "
            "extract(epoch FROM least(not_before, now() + interval '1 day') - now()) AS again "
            "FROM webhook_subscriptions WHERE id = :id"
        )
        self.do("UPDATE webhook_subscriptions SET not_before = 'infinity' WHERE id = :id")
        return row

    def away_for(self, interval: str) -> None:
        self.do(
            "UPDATE webhook_subscriptions SET failing_since = now() - CAST(:i AS interval) "
            "WHERE id = :id",
            i=interval,
        )

    def waiting(self) -> int:
        return int(self.do("SELECT count(*) FROM webhook_deliveries")[0])

    def got(self) -> list[str]:
        return [json.loads(request.content)["event"] for request in self.asked]


@pytest.fixture
def feed(monkeypatch: pytest.MonkeyPatch) -> Iterator[Feed]:
    feed = Feed()
    feed.do(
        "INSERT INTO organizations (id, name, slug) VALUES (:org, :slug, :slug)",
        slug=f"feed-{feed.org.hex[:8]}",
    )
    secret, key_ref = get_key_provider().encrypt(SECRET)
    feed.do(
        "INSERT INTO webhook_subscriptions (id, organization_id, url, events, secret_ciphertext, "
        "key_ref, not_before) VALUES (:id, :org, :url, '{audit.*}', :secret, :ref, 'infinity')",
        url=URL,
        secret=secret,
        ref=key_ref,
    )
    real = httpx.AsyncClient
    monkeypatch.setattr(
        "plimsoll_worker.webhooks.httpx.AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(feed.answer), **kw),
    )
    monkeypatch.setattr(webhooks, "resolved_targets", lambda url, **kw: ["93.184.216.34"])
    yield feed
    feed.do("DELETE FROM webhook_subscriptions")
    # The trail is only ever added to, and the owner is the one who may clean up.
    feed.do("DELETE FROM audit_logs")
    feed.do("DELETE FROM organizations WHERE id = :org")
    feed.engine.dispose()


async def test_a_receiver_that_is_away_for_an_hour_misses_nothing(feed: Feed) -> None:
    feed.answers = [httpx.ConnectError("refused at https://secret-token@siem")]
    await feed.happens("one", "two")
    first = await feed.work()
    assert (first.status, feed.waiting()) == ("ACTIVE", 2)
    assert first.failing_since is not None
    assert 0 < first.again <= webhooks.SOONEST_SECONDS
    assert "secret-token" not in first.last_error
    # The first holds the rest: one that is away is asked once.
    assert feed.got() == ["audit.one"]

    feed.away_for("1 hour")
    feed.answers = [503]
    await feed.happens("three")
    still = await feed.work()
    assert (still.status, feed.waiting()) == ("ACTIVE", 3)
    # And when it is back it does not wait long.
    assert webhooks.LATEST_SECONDS - 30 < still.again <= webhooks.LATEST_SECONDS

    feed.answers, tried = [200], [r.headers[DELIVERY_HEADER] for r in feed.asked]
    feed.asked.clear()
    back = await feed.work()
    assert feed.got() == ["audit.one", "audit.two", "audit.three"]
    assert (feed.waiting(), back.failing_since, back.last_error) == (0, None, None)
    # The same event has the same number, so a receiver that got it twice can tell.
    assert {feed.asked[0].headers[DELIVERY_HEADER]} == set(tried)
    ids = [json.loads(request.content)["id"] for request in feed.asked]
    assert len(set(ids)) == 3

    await feed.work()
    assert len(feed.asked) == 3


async def test_what_arrives_can_be_checked_and_goes_to_the_address_that_was(feed: Feed) -> None:
    await feed.happens("one")
    await feed.work()
    [request] = feed.asked
    assert verify(
        SECRET,
        request.content,
        request.headers[SIGNATURE_HEADER],
        request.headers[TIMESTAMP_HEADER],
    )
    assert request.url.host == "93.184.216.34"
    assert request.headers["host"] == "siem.example.com"
    assert request.extensions["sni_hostname"] == "siem.example.com"


async def test_an_event_it_does_not_want_does_not_hold_up_the_next(feed: Feed) -> None:
    feed.answers = [422, 200]
    await feed.happens("odd", "plain")
    after = await feed.work()
    assert feed.got() == ["audit.odd", "audit.plain"]
    assert (after.status, feed.waiting()) == ("ACTIVE", 0)
    assert "422" in after.last_error


@pytest.mark.parametrize("status", [302, 401, 404, 429, 500])
async def test_an_answer_about_the_receiver_keeps_the_event(feed: Feed, status: int) -> None:
    """A key that ran out or a path that moved is mended, and then it wants them."""
    feed.answers = [status]
    await feed.happens("one")
    after = await feed.work()
    assert (after.status, feed.waiting()) == ("ACTIVE", 1)


async def test_one_that_stays_away_is_suspended_and_starts_again_when_told(feed: Feed) -> None:
    feed.answers = [503]
    await feed.happens("one")
    await feed.work()
    feed.away_for("73 hours")
    after = await feed.work()
    assert (after.status, feed.waiting()) == ("SUSPENDED", 0)
    assert feed.do("SELECT action FROM audit_logs")[0] == "webhook.suspended"

    await feed.happens("while suspended")
    assert feed.waiting() == 0
    async with session_for_org(feed.org, EVERYTHING) as session:
        resumed = await repo.resume(session, feed.id)
    assert resumed is not None and resumed.status == "ACTIVE"
    feed.do("UPDATE webhook_subscriptions SET not_before = 'infinity'")
    await feed.happens("after")
    assert feed.waiting() == 1


async def test_a_name_that_points_inside_ends_it_and_one_that_is_lost_does_not(
    feed: Feed, monkeypatch: pytest.MonkeyPatch
) -> None:
    def says(refusal: Exception) -> None:
        def raises(url: str, **_: Any) -> list[str]:
            raise refusal

        monkeypatch.setattr(webhooks, "resolved_targets", raises)

    await feed.happens("one")
    says(NotResolved("no such name"))
    assert (await feed.work()).status == "ACTIVE"
    says(WebhookRefused("resolves to 169.254.169.254"))
    assert (await feed.work()).status == "SUSPENDED"
    assert feed.asked == []


async def test_what_is_rolled_back_was_never_announced(feed: Feed) -> None:
    with pytest.raises(RuntimeError):
        async with session_for_org(feed.org, EVERYTHING) as session:
            await outgoing.queue(session, org_id=feed.org, event="audit.one")
            raise RuntimeError
    assert feed.waiting() == 0


async def test_one_that_is_due_is_taken_by_one_worker_for_a_while(feed: Feed) -> None:
    """In a transaction that is never committed, so that no other worker sees it."""
    await feed.happens("one")
    async with session_for_org(feed.org, EVERYTHING) as session:
        await repo.resume(session, feed.id)
        first = await repo.claim(session, limit=100, hold_seconds=60)
        second = await repo.claim(session, limit=100, hold_seconds=60)
        await session.rollback()
    assert [(row.id, row.organization_id) for row in first if row.id == feed.id] == [
        (feed.id, feed.org)
    ]
    assert feed.id not in {row.id for row in second}


def test_it_asks_less_often_the_longer_it_has_been() -> None:
    assert [webhooks.next_try(s) for s in (0, 60, 3600)] == [5, 30, 300]
