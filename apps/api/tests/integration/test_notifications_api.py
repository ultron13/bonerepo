"""A run ends, and somebody is told. Mail, because its server can be one of ours."""

import os
import time
import uuid
from typing import Any

import httpx
import pytest

from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

pytestmark = pytest.mark.integration

PATH = "/api/v1/notification-channels"
MAIL = os.environ.get("PLIMSOLL_TEST_MAIL", "http://localhost:8025")


def _mail_to(address: str, wanted: int) -> list[dict[str, Any]]:
    deadline = time.monotonic() + 60
    while True:
        found = httpx.get(f"{MAIL}/api/v1/search", params={"query": f"to:{address}"}).json()
        if len(found["messages"]) >= wanted or time.monotonic() > deadline:
            return list(found["messages"])
        time.sleep(1)


def test_a_broken_limit_reaches_who_asked_and_nobody_else(admin_client: httpx.Client) -> None:
    test_id = _short_test(admin_client, seconds=10)
    test = admin_client.get(f"/api/v1/tests/{test_id}").json()
    mark = uuid.uuid4().hex[:8]
    theirs, others, everything = (f"{who}-{mark}@example.com" for who in ("own", "other", "all"))
    elsewhere = admin_client.post(
        "/api/v1/projects", json={"name": "Elsewhere", "projectKey": f"E{mark.upper()}"}
    ).json()["id"]
    channels = []
    for name, address, more in (
        ("own", theirs, {"projectId": test["projectId"]}),
        ("other", others, {"projectId": elsewhere}),
        ("all", everything, {"tell": "EVERYTHING"}),
    ):
        made = admin_client.post(
            PATH, json={"name": f"{name}-{mark}", "kind": "email", "target": address, **more}
        )
        assert made.status_code == 201, made.text
        channels.append(made.json()["id"])

    def run(threshold: float) -> dict[str, Any]:
        version = admin_client.get(f"/api/v1/tests/{test_id}").json()["version"]
        rule = {"name": "Quick", "metric": "p95", "operator": "lt", "threshold": threshold}
        changed = admin_client.patch(
            f"/api/v1/tests/{test_id}",
            json={"version": version, "slaRules": [{**rule, "unit": "ms"}]},
        )
        assert changed.status_code == 200, changed.text
        run_id = str(admin_client.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
        _await_status(admin_client, run_id, TERMINAL, timeout=300)
        return dict(admin_client.get(f"/api/v1/runs/{run_id}").json())

    try:
        good, bad = run(60_000), run(1)
        assert (good["slaResult"], bad["slaResult"]) == ("PASS", "FAIL")
        # The first message of a channel, then the news.
        assert len(_mail_to(everything, 3)) == 3
        own = _mail_to(theirs, 2)
        assert len(own) == 2
        assert own[0]["Subject"] == f"Short run, run {bad['runNumber']}, broke a limit"
        text = httpx.get(f"{MAIL}/api/v1/message/{own[0]['ID']}").json()["Text"]
        assert "Quick" in text
        assert f"/runs/{bad['id']}" in text
        assert len(_mail_to(others, 1)) == 1
        listed = {item["id"]: item for item in admin_client.get(PATH).json()["items"]}
        assert listed[channels[0]]["lastError"] is None
        assert listed[channels[0]]["shown"] == theirs
    finally:
        for channel in channels:
            assert admin_client.delete(f"{PATH}/{channel}").status_code == 204


def test_who_may_choose_and_what(admin_client: httpx.Client, viewer_client: httpx.Client) -> None:
    body = {"name": "x", "kind": "slack", "target": "https://example.com/hook"}
    assert viewer_client.post(PATH, json=body).status_code == 403
    assert viewer_client.get(PATH).status_code == 403
    refused = admin_client.post(PATH, json=body)
    assert refused.status_code == 422
    assert "hooks.slack.com" in refused.text
    unknown = {
        "name": "x",
        "kind": "email",
        "target": "a@example.com",
        "projectId": str(uuid.uuid4()),
    }
    assert admin_client.post(PATH, json=unknown).status_code == 404
