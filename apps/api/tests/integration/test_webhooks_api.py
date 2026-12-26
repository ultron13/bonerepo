"""Subscribing to what happens here, and where a subscription may point.

The delivery behaviour -- signing, retries, suspension -- is covered by the
worker's tests, against a receiver that can misbehave on demand. This covers the
surface an operator touches, and the refusals that make it safe to expose.
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
import sqlalchemy as sa

from tests.integration.test_tenant_isolation import _owner_connection

pytestmark = pytest.mark.integration


def _create(client: httpx.Client, **overrides: object) -> httpx.Response:
    body: dict[str, object] = {
        # Resolves, and to a public address. example.com is reserved for
        # exactly this and answers with one.
        "url": "https://example.com/hooks",
        "events": ["audit.*"],
    }
    body.update(overrides)
    return client.post("/api/v1/webhooks", json=body)


def test_a_subscription_shows_its_secret_once(admin_client: httpx.Client) -> None:
    created = _create(admin_client).json()
    assert created["secret"], created

    listed = admin_client.get("/api/v1/webhooks").json()["items"]
    mine = next(item for item in listed if item["id"] == created["id"])
    assert "secret" not in mine
    admin_client.delete(f"/api/v1/webhooks/{created['id']}")


def test_a_secret_is_generated_when_none_is_given(admin_client: httpx.Client) -> None:
    """A secret somebody has to invent is a secret somebody will invent badly."""
    created = _create(admin_client).json()
    assert len(created["secret"]) >= 32
    admin_client.delete(f"/api/v1/webhooks/{created['id']}")


@pytest.mark.parametrize(
    "url",
    [
        "https://localhost/hooks",
        "https://127.0.0.1/hooks",
    ],
)
def test_a_url_pointing_at_this_process_is_refused(admin_client: httpx.Client, url: str) -> None:
    """Refused whatever the configuration. This stack permits private
    addresses -- an on-premises SIEM is a real deployment -- and loopback is
    still where the control plane's own internals answer."""
    response = _create(admin_client, url=url)
    assert response.status_code == 422, response.text


def test_plain_http_is_refused(admin_client: httpx.Client) -> None:
    """A signed delivery over HTTP is readable by anything on the path, and
    the payload says who did what and when."""
    assert _create(admin_client, url="http://example.com/hooks").status_code == 422


def test_a_host_that_does_not_resolve_is_refused(admin_client: httpx.Client) -> None:
    """A subscription that can never deliver is better refused than stored:
    otherwise its first failure is a suspension nobody asked for."""
    response = _create(admin_client, url="https://nothing-here.invalid/hooks")
    assert response.status_code == 422
    assert "does not resolve" in response.text


def test_an_unknown_event_name_is_refused(admin_client: httpx.Client) -> None:
    """A typo would otherwise produce a subscription that is configured, looks
    right, and never fires."""
    assert _create(admin_client, events=["audit.everything"]).status_code == 422


def test_deleting_is_idempotent(admin_client: httpx.Client) -> None:
    created = _create(admin_client).json()
    assert admin_client.delete(f"/api/v1/webhooks/{created['id']}").status_code == 204
    assert admin_client.delete(f"/api/v1/webhooks/{created['id']}").status_code == 204


def test_a_viewer_cannot_see_or_create_subscriptions(viewer_client: httpx.Client) -> None:
    """A subscription is a copy of the audit trail leaving the building, and
    the trail names people."""
    assert viewer_client.get("/api/v1/webhooks").status_code == 403
    assert _create(viewer_client).status_code == 403


def test_creating_a_subscription_is_itself_audited(admin_client: httpx.Client) -> None:
    created = _create(admin_client).json()
    entries = admin_client.get("/api/v1/audit-logs?action=webhook.created").json()["items"]
    assert any(entry["entityId"] == created["id"] for entry in entries)
    # The URL is recorded; the secret never is.
    mine = next(entry for entry in entries if entry["entityId"] == created["id"])
    assert created["secret"] not in str(mine)
    admin_client.delete(f"/api/v1/webhooks/{created['id']}")


def test_a_subscription_says_how_it_is_doing_and_can_be_started_again(
    admin_client: httpx.Client,
) -> None:
    created = _create(admin_client, events=["run.failed"]).json()
    assert (created["waiting"], created["failingSince"], created["lastError"]) == (0, None, None)
    resumed = admin_client.post(f"/api/v1/webhooks/{created['id']}/resume")
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "ACTIVE"
    assert "secret" not in resumed.json()
    admin_client.delete(f"/api/v1/webhooks/{created['id']}")
    assert admin_client.post(f"/api/v1/webhooks/{created['id']}/resume").status_code == 404


def test_a_viewer_cannot_start_one_again(viewer_client: httpx.Client) -> None:
    assert viewer_client.post(f"/api/v1/webhooks/{uuid.uuid4()}/resume").status_code == 403


def test_a_finished_run_announces_itself(
    run_events: uuid.UUID, completed_run: str, admin_org: uuid.UUID
) -> None:
    """The event a pipeline waits for.

    Three run events were once advertised by the API and published by nothing: a
    subscription to `run.completed` was accepted, stored, listed, and never fired.
    There is nothing to raise when an event is never produced, so the only way to
    know is to look for it.
    """
    with _owner_connection(admin_org) as connection:
        rows = connection.execute(
            sa.text("SELECT body FROM webhook_deliveries WHERE webhook_id = :id"),
            {"id": run_events},
        )
        bodies = [json.loads(raw) for (raw,) in rows]
    [mine] = [b for b in bodies if b["entity"]["id"] == completed_run]
    assert mine["event"] == "run.completed"
    # A run is not an action somebody took, so nobody is named as its actor.
    assert (mine["actorId"], mine["apiKeyId"]) == (None, None)
