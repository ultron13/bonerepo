"""What somebody tried and was refused: one event and one count, and no secret in either."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.dependencies import within_rate
from plimsoll_api.errors import PlimsollError
from plimsoll_api.security.secrets import get_key_provider
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.seed import DEMO_TEST_ID
from plimsoll_api.services import security_events
from tests.integration.conftest import ADMIN, API_URL
from tests.integration.test_api_keys import _as_key, _create
from tests.integration.test_auth_endpoints import _refresh, _sign_in
from tests.integration.test_auth_throttle import _clean_counters  # noqa: F401
from tests.integration.test_preflight import api_host_elsewhere  # noqa: F401
from tests.integration.test_tenant_isolation import _owner_connection

pytestmark = pytest.mark.integration

GUESS = "a-guess-that-must-not-be-kept"


def _count(name: str, reason: str) -> float:
    body = httpx.get(f"{API_URL}/metrics", timeout=15).text
    found = re.search(rf'^{name}_total\{{reason="{reason}"\}} (\S+)$', body, re.M)
    assert found, (name, reason)
    return float(found[1])


def _entries(client: httpx.Client, action: str, **narrower: str) -> list[dict[str, Any]]:
    answer = client.get("/api/v1/audit-logs", params={"action": action, "limit": 200, **narrower})
    return list(answer.json()["items"])


def _more(client: httpx.Client, action: str, than: int) -> list[dict[str, Any]]:
    """They are written just after the answer. What came since, newest first."""
    deadline = time.monotonic() + 10
    while len(found := _entries(client, action)) <= than and time.monotonic() < deadline:
        time.sleep(0.2)
    return found[: len(found) - than]


def _guess(email: str) -> int:
    return httpx.post(
        f"{API_URL}/api/v1/auth/login", json={"email": email, "password": GUESS}, timeout=30
    ).status_code


@pytest.fixture
def me(admin_client: httpx.Client) -> str:
    return str(admin_client.get("/api/v1/auth/me").json()["id"])


@pytest.fixture
def feed(admin_org: uuid.UUID) -> Iterator[Any]:
    """What a subscription to the whole trail is due. Never sent: it is held for ever."""
    webhook = uuid.uuid4()
    held, key_ref = get_key_provider().encrypt(b"held")
    with _owner_connection(admin_org) as connection:
        connection.execute(
            sa.text(
                "INSERT INTO webhook_subscriptions (id, organization_id, url, events, "
                "secret_ciphertext, key_ref, not_before) VALUES (:id, :org, "
                "'https://siem.invalid/x', '{audit.*}', :secret, :ref, 'infinity')"
            ),
            {"id": webhook, "org": admin_org, "secret": held, "ref": key_ref},
        )

    def due(event: str) -> list[dict[str, Any]]:
        with _owner_connection(admin_org) as connection:
            rows = connection.execute(
                sa.text("SELECT body FROM webhook_deliveries WHERE webhook_id = :id ORDER BY seq"),
                {"id": webhook},
            )
            return [body for (raw,) in rows if (body := json.loads(raw))["event"] == event]

    yield due
    with _owner_connection(admin_org) as connection:
        connection.execute(
            sa.text("DELETE FROM webhook_subscriptions WHERE id = :id"), {"id": webhook}
        )


def test_a_refused_sign_in(admin_client: httpx.Client, me: str, feed: Any) -> None:
    before = _count("plimsoll_auth_failures", "password")
    had = len(_entries(admin_client, "auth.sign_in_refused"))

    assert _guess(ADMIN["email"]) == 401

    [entry] = _more(admin_client, "auth.sign_in_refused", had)
    assert _count("plimsoll_auth_failures", "password") == before + 1
    # On that account, by nobody who can be named, from somewhere.
    assert (entry["entityId"], entry["userId"], entry["apiKeyId"]) == (me, None, None)
    assert entry["ipAddress"]
    [sent] = feed("audit.auth.sign_in_refused")
    assert sent["entity"] == {"type": "user", "id": me}
    assert sent["address"] == entry["ipAddress"]
    assert sent["actorId"] is None
    for said in (json.dumps(entry), json.dumps(sent)):
        assert GUESS not in said
        assert ADMIN["email"] not in said


def test_a_refused_sign_in_to_no_account_is_counted_and_in_nobodys_trail(
    admin_client: httpx.Client,
) -> None:
    before = _count("plimsoll_auth_failures", "password")
    had = len(_entries(admin_client, "auth.sign_in_refused"))
    assert _guess(f"nobody-{uuid.uuid4().hex[:8]}@example.com") == 401
    assert _count("plimsoll_auth_failures", "password") == before + 1
    time.sleep(1)
    assert len(_entries(admin_client, "auth.sign_in_refused")) == had


def test_a_sign_in_that_is_throttled_is_one_event_however_often_it_knocks(
    admin_client: httpx.Client, me: str
) -> None:
    before = _count("plimsoll_auth_failures", "throttled")
    had = len(_entries(admin_client, "auth.sign_in_throttled"))

    refused = [_guess(ADMIN["email"]) for _ in range(14)].count(429)

    assert refused > 1
    assert _count("plimsoll_auth_failures", "throttled") == before + refused
    [entry] = _more(admin_client, "auth.sign_in_throttled", had)
    assert entry["entityId"] == me
    time.sleep(1)
    assert len(_entries(admin_client, "auth.sign_in_throttled")) == had + 1


def test_a_replayed_session(admin_client: httpx.Client, me: str, feed: Any) -> None:
    before = _count("plimsoll_auth_failures", "replayed")
    had = len(_entries(admin_client, "auth.session_replayed"))
    first = _sign_in()
    second = _refresh(first).cookies["plimsoll_refresh"]
    _refresh(second)

    assert _refresh(first).status_code == 401
    # The session has ended: again is nothing new.
    assert _refresh(first).status_code == 401

    [entry] = _more(admin_client, "auth.session_replayed", had)
    assert _count("plimsoll_auth_failures", "replayed") == before + 1
    assert (entry["entityId"], entry["userId"]) == (me, None)
    [sent] = feed("audit.auth.session_replayed")
    assert first not in json.dumps([entry, sent])


def test_a_refused_target(
    admin_client: httpx.Client,
    me: str,
    api_host_elsewhere: str,  # noqa: F811
) -> None:
    before = _count("plimsoll_refused", "target")
    had = len(_entries(admin_client, "run.target_refused"))

    assert admin_client.post(f"/api/v1/tests/{DEMO_TEST_ID}/runs").status_code == 422

    [entry] = _more(admin_client, "run.target_refused", had)
    assert _count("plimsoll_refused", "target") == before + 1
    assert (entry["userId"], entry["entityId"]) == (me, str(DEMO_TEST_ID))
    assert api_host_elsewhere in entry["metadata"]["reason"]


async def test_a_caller_over_its_rate_is_one_event_a_minute(
    admin_client: httpx.Client, admin_org: uuid.UUID, me: str
) -> None:
    had = len(_entries(admin_client, "caller.throttled"))
    who = AccessClaims(user_id=uuid.UUID(me), organization_id=admin_org, role="ORG_ADMIN")
    # In one minute, and not over the edge of it.
    if time.time() % 60 > 55:
        await asyncio.sleep(6)
    bucket, refused = f"test-{uuid.uuid4().hex[:8]}", 0
    for _ in range(5):
        try:
            await within_rate(who, bucket, me, 2)
        except PlimsollError:
            refused += 1
    await security_events.finish()
    assert refused == 3
    [entry] = _more(admin_client, "caller.throttled", had)
    assert entry["metadata"] == {"of": bucket, "perMinute": 2}


def test_what_a_key_did_names_the_key(admin_client: httpx.Client, feed: Any) -> None:
    key = _create(admin_client, scopes=["project.read", "project.write"])
    with _as_key(str(key["secret"])) as client:
        project = client.post(
            "/api/v1/projects",
            json={"name": "By a key", "projectKey": f"K{uuid.uuid4().hex[:8].upper()}"},
        )
    assert project.status_code == 201, project.text

    [entry] = _entries(admin_client, "project.created", apiKeyId=str(key["id"]))
    assert (entry["entityId"], entry["userId"]) == (project.json()["id"], None)
    [sent] = [e for e in feed("audit.project.created") if e["apiKeyId"] == key["id"]]
    assert sent["actorId"] is None
    assert str(key["secret"]) not in json.dumps([entry, sent])


def test_a_key_that_is_none_is_counted() -> None:
    before = _count("plimsoll_auth_failures", "api_key")
    with _as_key("plim_live_" + "0" * 43) as client:
        assert client.get("/api/v1/projects").status_code == 401
    assert _count("plimsoll_auth_failures", "api_key") == before + 1
