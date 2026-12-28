"""A run ends, and the commit it ran says how. The script fixture plays GitHub."""

import json
import os
import time
import uuid
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import verdicts
from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

# ruff: noqa: ASYNC212, ASYNC251 - the client blocks, and nothing else here waits for it.
pytestmark = pytest.mark.integration

FIXTURE = os.environ.get("PLIMSOLL_TEST_FIXTURE", "http://localhost:8081")
GOOD = "plimsoll:plimsoll-fixture-token"


def _said(run_id: str, wanted: int, seconds: int = 60) -> list[dict[str, Any]]:
    deadline = time.monotonic() + seconds
    while True:
        lines = httpx.get(f"{FIXTURE}/statuses").text.splitlines()
        asked = [json.loads(line) for line in lines]
        found = [
            {**json.loads(item["body"]), "path": item["path"]}
            for item in asked
            if run_id in item["body"]
        ]
        if len(found) >= wanted or time.monotonic() > deadline:
            return found
        time.sleep(1)


def _token(client: httpx.Client, secret: str, kind: str = "GIT_TOKEN") -> str:
    made = client.post(
        "/api/v1/credentials",
        json={"name": f"t-{uuid.uuid4().hex[:8]}", "kind": kind, "secret": secret},
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _connected(client: httpx.Client, secret: str) -> tuple[str, dict[str, Any], dict[str, Any]]:
    test_id = _short_test(client, seconds=10)
    test = client.get(f"/api/v1/tests/{test_id}").json()
    repo_id = test["plans"][0]["scriptRepoId"]
    changed = client.patch(
        f"/api/v1/script-repos/{repo_id}", json={"verdictCredentialId": _token(client, secret)}
    )
    assert changed.status_code == 200, changed.text
    assert secret not in changed.text
    return test_id, test, changed.json()


def _run(client: httpx.Client, test_id: str, **body: Any) -> dict[str, Any]:
    started = client.post(f"/api/v1/tests/{test_id}/runs", json=body)
    assert started.status_code == 201, started.text
    run_id = str(started.json()["id"])
    _await_status(client, run_id, TERMINAL, timeout=300)
    return dict(client.get(f"/api/v1/runs/{run_id}").json())


async def test_a_commit_is_told_that_it_goes_on_and_then_how_it_ended(
    admin_client: httpx.Client,
) -> None:
    test_id, test, repo = _connected(admin_client, GOOD)
    key = admin_client.get(f"/api/v1/projects/{test['projectId']}").json()["projectKey"]

    good = _run(admin_client, test_id)
    said = _said(good["id"], 2)
    assert [item["state"] for item in said] == ["pending", "success"], good["summary"]
    assert {item["context"] for item in said} == {f"plimsoll/{key}/Short run"}
    commit = good["configurationSnapshot"]["plans"][0]["commitSha"]
    assert said[1]["path"] == f"/api/v3/repos/public/plans/statuses/{commit}"
    assert said[1]["target_url"].endswith(f"/runs/{good['id']}")

    rule = {"name": "Quick", "metric": "p95", "operator": "lt", "threshold": 1, "unit": "ms"}
    version = admin_client.get(f"/api/v1/tests/{test_id}").json()["version"]
    limited = {"version": version, "slaRules": [rule]}
    assert admin_client.patch(f"/api/v1/tests/{test_id}", json=limited).status_code == 200
    bad = _run(admin_client, test_id)
    last = _said(bad["id"], 2)[-1]
    assert last["state"] == "failure"
    assert last["description"] == f"Run {bad['runNumber']} broke a limit."

    # One user's pass must not look like a load test that passed.
    check = _run(admin_client, test_id, check=True)
    assert _said(check["id"], 1, seconds=8) == []

    kept = admin_client.get(f"/api/v1/script-repos/{repo['id']}").json()
    assert kept["verdictError"] is None and kept["verdictSentAt"]
    # The earlier run has nothing more to say of a commit that a later one has judged.
    org = admin_client.get("/api/v1/auth/me").json()["organizationId"]
    async with session_for_org(uuid.UUID(org), EVERYTHING) as session:
        first = await verdicts.to_tell(session, uuid.UUID(good["id"]))
        second = await verdicts.to_tell(session, uuid.UUID(bad["id"]))
    assert first and first.superseded and second and not second.superseded


async def test_a_token_that_is_refused_is_said_and_a_better_one_still_tells(
    admin_client: httpx.Client,
) -> None:
    test_id, _, repo = _connected(admin_client, "plimsoll:not-the-token")
    run = _run(admin_client, test_id)
    path = f"/api/v1/script-repos/{repo['id']}"
    deadline = time.monotonic() + 30
    while not (error := admin_client.get(path).json()["verdictError"]):
        assert time.monotonic() < deadline
        time.sleep(1)
    assert "does not know the token" in error
    assert _said(run["id"], 1, seconds=1) == []

    better = _token(admin_client, GOOD)
    changed = admin_client.patch(path, json={"verdictCredentialId": better}).json()
    assert changed["verdictError"] is None
    org = uuid.UUID(admin_client.get("/api/v1/auth/me").json()["organizationId"])
    async with session_for_org(org, EVERYTHING) as session:
        # As a minute would, or four.
        await session.execute(
            sa.text("UPDATE run_verdicts SET due_at = now() WHERE run_id = :run"),
            {"run": run["id"]},
        )
    [told] = _said(run["id"], 1)
    assert told["state"] == "success"
    # What is in use cannot be deleted from under it.
    assert admin_client.delete(f"/api/v1/credentials/{better}").status_code == 409


def test_who_may_choose_and_what(admin_client: httpx.Client, viewer_client: httpx.Client) -> None:
    test = admin_client.get(f"/api/v1/tests/{_short_test(admin_client)}").json()
    path = f"/api/v1/script-repos/{test['plans'][0]['scriptRepoId']}"
    token = _token(admin_client, "x:y")
    assert viewer_client.patch(path, json={"verdictCredentialId": token}).status_code == 403
    for kind in ("GIT_SSH_KEY", "VARIABLE"):
        wrong = {"verdictCredentialId": _token(admin_client, "secret", kind)}
        refused = admin_client.patch(path, json=wrong)
        assert refused.status_code == 422 and "Git token" in refused.text
    nobody = {"verdictCredentialId": str(uuid.uuid4())}
    assert admin_client.patch(path, json=nobody).status_code == 422
    elsewhere = admin_client.post(
        f"/api/v1/projects/{test['projectId']}/script-repos",
        json={
            "name": "elsewhere",
            "repoUrl": "https://gitlab.com/acme/plans.git",
            "planPath": "a.jmx",
            "verdictCredentialId": token,
        },
    )
    assert elsewhere.status_code == 422 and "is not GitHub" in elsewhere.text
    # Bound to where it was first used, so it cannot be sent anywhere else.
    assert admin_client.patch(path, json={"verdictCredentialId": token}).status_code == 200
    moved = admin_client.post(
        f"/api/v1/projects/{test['projectId']}/script-repos",
        json={
            "name": "moved",
            "repoUrl": "https://github.com/acme/plans.git",
            "planPath": "a.jmx",
            "verdictCredentialId": token,
        },
    )
    assert moved.status_code == 422 and "cannot be sent" in moved.text
    off = admin_client.patch(path, json={"verdictCredentialId": None})
    assert off.status_code == 200 and off.json()["verdictCredentialId"] is None
