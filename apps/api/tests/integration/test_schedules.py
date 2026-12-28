"""A schedule starts its test once for each of its times, or says why it did not.

Time is not waited for: the moment a schedule is due is moved into the past, and the
stack's own worker does the rest.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import runs
from plimsoll_api.services.runs import Scheduled
from tests.integration.test_notifications_api import MAIL, _mail_to
from tests.integration.test_run_execution import _short_test

pytestmark = pytest.mark.integration

OWNER = sa.create_engine(
    os.environ.get(
        "PLIMSOLL_TEST_MIGRATION_URL",
        "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
    )
)
NIGHTLY = {"cron": "0 2 * * *", "timezone": "Europe/Berlin"}


def _due(org_id: uuid.UUID, schedule_id: str, ago: timedelta, **also: Any) -> datetime:
    moment = datetime.now(UTC) - ago
    values = {"next_run_at": moment, "not_before": None, **also}
    with OWNER.begin() as connection:
        connection.execute(
            sa.text("SELECT set_config('app.current_org_id', :org, true)"), {"org": str(org_id)}
        )
        connection.execute(
            sa.text(
                "UPDATE schedules SET "  # noqa: S608
                + ", ".join(f"{name} = :{name}" for name in values)
                + " WHERE id = :id"
            ),
            {**values, "id": schedule_id},
        )
    return moment


def _wait(client: httpx.Client, test_id: str, until: Any) -> dict[str, Any]:
    deadline = time.monotonic() + 60
    while True:
        [item] = client.get(f"/api/v1/tests/{test_id}/schedules").json()["items"]
        if until(item):
            return dict(item)
        assert time.monotonic() < deadline, item
        time.sleep(1)


def _runs(client: httpx.Client, test_id: str) -> list[dict[str, Any]]:
    project = client.get(f"/api/v1/tests/{test_id}").json()["projectId"]
    items = client.get(f"/api/v1/projects/{project}/runs", params={"limit": 200}).json()["items"]
    return [run for run in items if run["performanceTestId"] == test_id]


@pytest.fixture
def admin_id(admin_client: httpx.Client) -> uuid.UUID:
    return uuid.UUID(admin_client.get("/api/v1/auth/me").json()["id"])


@pytest.fixture
def test_id(admin_client: httpx.Client) -> Iterator[str]:
    made = _short_test(admin_client, seconds=10)
    yield made
    for item in admin_client.get(f"/api/v1/tests/{made}/schedules").json()["items"]:
        admin_client.delete(f"/api/v1/schedules/{item['id']}")
    for run in _runs(admin_client, made):
        admin_client.post(f"/api/v1/runs/{run['id']}/cancel")


def _schedule(client: httpx.Client, test_id: str, body: dict[str, Any]) -> dict[str, Any]:
    made = client.post(f"/api/v1/tests/{test_id}/schedules", json=body)
    assert made.status_code == 201, made.text
    return dict(made.json())


def test_one_run_for_each_time_however_often_it_is_looked_at(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    made = _schedule(admin_client, test_id, NIGHTLY)
    assert len(made["upcoming"]) == 3
    assert made["runsAs"] == "admin@demo.plimsoll.dev"
    moment = _due(admin_org, made["id"], timedelta(seconds=1))

    after = _wait(admin_client, test_id, lambda item: item["lastRunId"])
    run = admin_client.get(f"/api/v1/runs/{after['lastRunId']}").json()
    assert run["triggerSource"] == "SCHEDULE"
    assert after["lastError"] is None
    assert datetime.fromisoformat(after["upcoming"][0]) > datetime.now(UTC)

    # As if the worker had died after starting it and before saying so.
    _due(admin_org, made["id"], timedelta(0), next_run_at=moment, last_run_id=None)
    again = _wait(admin_client, test_id, lambda item: item["lastRunId"])
    assert again["lastRunId"] == after["lastRunId"]
    assert len(_runs(admin_client, test_id)) == 1


@pytest.fixture
def snapshot(admin_client: httpx.Client, test_id: str) -> dict[str, Any]:
    run = admin_client.post(f"/api/v1/tests/{test_id}/runs").json()
    return dict(run["configurationSnapshot"])


async def test_two_workers_at_the_same_moment_start_one_run(
    admin_org: uuid.UUID, admin_id: uuid.UUID, test_id: str, snapshot: dict[str, Any]
) -> None:
    """Past the claim, which holds a schedule only for so long: the row itself refuses."""
    principal = AccessClaims(user_id=admin_id, organization_id=admin_org, role="ORG_ADMIN")
    which = Scheduled(uuid.uuid4(), datetime.now(UTC))

    async def start() -> Any:
        async with session_for_org(admin_org, EVERYTHING) as session:
            return await runs.create(session, principal, uuid.UUID(test_id), snapshot, which)

    results = await asyncio.gather(start(), start(), return_exceptions=True)
    refused = [result for result in results if isinstance(result, BaseException)]
    assert len(refused) == 1
    assert isinstance(refused[0], IntegrityError)


def test_once_is_once(admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str) -> None:
    when = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    made = _schedule(admin_client, test_id, {"at": when})
    assert len(made["upcoming"]) == 1
    _due(admin_org, made["id"], timedelta(seconds=1))
    after = _wait(admin_client, test_id, lambda item: item["lastRunId"])
    assert after["upcoming"] == []


def test_one_that_cannot_start_says_why_there_and_to_who_is_told(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    mark = uuid.uuid4().hex[:8]
    channel = admin_client.post(
        "/api/v1/notification-channels",
        json={"name": mark, "kind": "email", "target": f"{mark}@example.com"},
    ).json()
    made = _schedule(admin_client, test_id, NIGHTLY)
    project = admin_client.get(f"/api/v1/tests/{test_id}").json()["projectId"]
    limits = f"/api/v1/projects/{project}/limits"
    admin_client.put(limits, json={"maxDurationSeconds": 1})
    try:
        _due(admin_org, made["id"], timedelta(minutes=5))
        waiting = _wait(admin_client, test_id, lambda item: item["lastError"])
        assert "this project may run one for 1" in waiting["lastError"]
        # Still wanted, and tried again until it is too late to be that run.
        assert datetime.fromisoformat(waiting["upcoming"][0]) < datetime.now(UTC)

        late = timedelta(minutes=16)
        _due(admin_org, made["id"], late, last_error_at=datetime.now(UTC))
        given_up = _wait(
            admin_client,
            test_id,
            lambda item: datetime.fromisoformat(item["upcoming"][0]) > datetime.now(UTC),
        )
        assert "this project may run one for 1" in given_up["lastError"]
        assert given_up["enabled"] is True
        assert _runs(admin_client, test_id) == []
        [news, *_] = _mail_to(f"{mark}@example.com", 2)
        assert "did not start" in news["Subject"]
        text = httpx.get(f"{MAIL}/api/v1/message/{news['ID']}").json()["Text"]
        assert "this project may run one for 1" in text and f"/tests/{test_id}" in text
    finally:
        admin_client.put(limits, json={})
        admin_client.delete(f"/api/v1/notification-channels/{channel['id']}")


def test_a_night_that_was_missed_is_not_made_up_for_in_the_morning(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    made = _schedule(admin_client, test_id, NIGHTLY)
    _due(admin_org, made["id"], timedelta(hours=6))
    after = _wait(admin_client, test_id, lambda item: item["lastError"])
    assert after["lastError"] == "No worker was running at that time."
    assert datetime.fromisoformat(after["upcoming"][0]) > datetime.now(UTC)
    assert _runs(admin_client, test_id) == []


def test_it_runs_with_what_its_person_may_do_that_day(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    email = f"leaver-{uuid.uuid4().hex[:8]}@example.com"
    invited = admin_client.post(
        "/api/v1/users", json={"email": email, "name": "L", "orgRole": "PERFORMANCE_ENGINEER"}
    ).json()
    with httpx.Client(base_url=admin_client.base_url, timeout=30) as leaver:
        token = leaver.post(
            "/api/v1/auth/login", json={"email": email, "password": invited["temporaryPassword"]}
        ).json()["accessToken"]
        leaver.headers["Authorization"] = f"Bearer {token}"
        made = _schedule(leaver, test_id, NIGHTLY)
    assert admin_client.post(f"/api/v1/users/{invited['id']}/deactivate").status_code == 200
    _due(admin_org, made["id"], timedelta(seconds=1))
    off = _wait(admin_client, test_id, lambda item: not item["enabled"])
    assert email in off["lastError"] and "can no longer run tests" in off["lastError"]
    assert off["upcoming"] == [] and _runs(admin_client, test_id) == []

    # Somebody else turns it on, and answers for it from then on.
    on = admin_client.patch(f"/api/v1/schedules/{made['id']}", json={"enabled": True}).json()
    assert on["runsAs"] == "admin@demo.plimsoll.dev"
    assert on["enabled"] is True and on["lastError"] is None
    assert datetime.fromisoformat(on["upcoming"][0]) > datetime.now(UTC)


def test_it_stops_when_its_person_loses_the_project(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    """They may still run tests, and not this one."""
    email = f"moved-{uuid.uuid4().hex[:8]}@example.com"
    engineer = {"email": email, "name": "M", "orgRole": "PERFORMANCE_ENGINEER"}
    invited = admin_client.post("/api/v1/users", json=engineer).json()
    project = admin_client.get(f"/api/v1/tests/{test_id}").json()["projectId"]
    access = f"/api/v1/projects/{project}/access"
    with httpx.Client(base_url=admin_client.base_url, timeout=30) as moved:
        token = moved.post(
            "/api/v1/auth/login", json={"email": email, "password": invited["temporaryPassword"]}
        ).json()["accessToken"]
        moved.headers["Authorization"] = f"Bearer {token}"
        made = _schedule(moved, test_id, NIGHTLY)
    # It is said before it is done.
    assert admin_client.get(access).json()["schedulesStop"] != []
    assert admin_client.put(access, json={"access": "MEMBERS"}).status_code == 200
    try:
        _due(admin_org, made["id"], timedelta(seconds=1))
        off = _wait(admin_client, test_id, lambda item: not item["enabled"])
        assert email in off["lastError"] and "in this project" in off["lastError"]
        assert _runs(admin_client, test_id) == []
    finally:
        admin_client.put(access, json={"access": "ORGANIZATION"})


def test_a_deleted_test_runs_no_more(
    admin_client: httpx.Client, admin_org: uuid.UUID, test_id: str
) -> None:
    made = _schedule(admin_client, test_id, NIGHTLY)
    assert admin_client.delete(f"/api/v1/tests/{test_id}").status_code == 204
    assert admin_client.post(f"/api/v1/tests/{test_id}/runs").status_code == 404
    _due(admin_org, made["id"], timedelta(seconds=1))
    off = _wait(admin_client, test_id, lambda item: not item["enabled"])
    assert off["lastError"] == "This test was deleted."


def test_who_may_and_what(
    admin_client: httpx.Client, viewer_client: httpx.Client, test_id: str
) -> None:
    path = f"/api/v1/tests/{test_id}/schedules"
    assert viewer_client.get(path).status_code == 200
    assert viewer_client.post(path, json=NIGHTLY).status_code == 403
    for body, said in (
        ({}, "either cron or at"),
        ({**NIGHTLY, "at": "2099-01-01T00:00:00Z"}, "either cron or at"),
        ({"cron": "* * * * *"}, "five minutes apart"),
        ({"cron": "0 9 * * *", "timezone": "Nowhere"}, "not a time zone"),
        ({"at": "2020-01-01T00:00:00Z"}, "has passed"),
    ):
        refused = admin_client.post(path, json=body)
        assert refused.status_code == 422 and said in refused.text, refused.text
    # A key could be revoked and leave this behind.
    key = admin_client.post(
        "/api/v1/api-keys", json={"name": uuid.uuid4().hex, "scopes": ["test.write", "test.read"]}
    ).json()
    with httpx.Client(base_url=admin_client.base_url, timeout=30) as pipeline:
        pipeline.headers["Authorization"] = f"Bearer {key['secret']}"
        refused = pipeline.post(path, json=NIGHTLY)
        assert refused.status_code == 403 and "not by an API key" in refused.text
    made = _schedule(admin_client, test_id, NIGHTLY)
    one = f"/api/v1/schedules/{made['id']}"
    assert viewer_client.patch(one, json={"enabled": False}).status_code == 403
    assert viewer_client.delete(one).status_code == 403
    paused = admin_client.patch(one, json={"enabled": False}).json()
    assert paused["enabled"] is False and paused["upcoming"] == []
    assert admin_client.delete(one).status_code == 204
    assert admin_client.delete(one).status_code == 404
