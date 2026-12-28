"""A project may be given less than its organisation has, and never more."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from plimsoll_api.seed import DEMO_API_HOST, DEMO_TEST_ID

pytestmark = pytest.mark.integration

POLICY = "/api/v1/target-policy"
OPEN = {
    "allowlist": [DEMO_API_HOST],
    "maxVirtualUsers": None,
    "maxDurationSeconds": None,
    "projectsNeedTargets": False,
}


@pytest.fixture
def project(admin_client: httpx.Client) -> Iterator[dict[str, Any]]:
    """A project of its own, with a copy of the demo's test."""
    created = admin_client.post(
        "/api/v1/projects",
        json={"name": "Limited", "projectKey": f"L{uuid.uuid4().hex[:8].upper()}"},
    ).json()
    demo = admin_client.get(f"/api/v1/tests/{DEMO_TEST_ID}").json()
    repo = admin_client.post(
        f"/api/v1/projects/{created['id']}/script-repos",
        json={
            "name": "plans",
            "repoUrl": "http://script-fixture/public/plans.git",
            "planPath": "perf/checkout.jmx",
            "defaultRef": "main",
        },
    ).json()
    test = admin_client.post(
        f"/api/v1/projects/{created['id']}/tests",
        json={
            "name": "limited",
            "configuration": {
                "virtualUsers": 2,
                "durationSeconds": 60,
                "generatorPoolId": demo["configuration"]["generatorPoolId"],
            },
            "plans": [{"scriptRepoId": repo["id"], "virtualUsers": 2}],
        },
    ).json()
    try:
        yield {"id": created["id"], "test": test["id"], "path": f"/api/v1/projects/{created['id']}"}
    finally:
        admin_client.put(POLICY, json=OPEN)


def _checks(client: httpx.Client, test_id: str) -> dict[str, tuple[str, str]]:
    body = client.post(f"/api/v1/tests/{test_id}/validate").json()
    return {check["code"]: (check["status"], check["detail"]) for check in body["checks"]}


def test_a_project_starts_with_what_its_organisation_has(
    admin_client: httpx.Client, project: dict[str, Any]
) -> None:
    body = admin_client.get(f"{project['path']}/limits").json()
    assert body == {
        "targets": None,
        "maxVirtualUsers": None,
        "maxDurationSeconds": None,
        "effectiveTargets": [DEMO_API_HOST],
        "virtualUsersInUse": 0,
    }
    assert {status for status, _ in _checks(admin_client, project["test"]).values()} == {"PASS"}


def test_a_project_reaches_only_its_own_targets(
    admin_client: httpx.Client, project: dict[str, Any]
) -> None:
    path = f"{project['path']}/limits"
    admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST, ".example.com"]})
    outside = admin_client.put(path, json={"targets": ["example.org"]})
    assert outside.status_code == 422
    assert "outside the targets this organisation permits" in outside.json()["error"]["message"]

    given = admin_client.put(path, json={"targets": ["api.example.com"]})
    assert given.json()["effectiveTargets"] == ["api.example.com"]
    status, detail = _checks(admin_client, project["test"])["TARGET_ALLOWED"]
    assert status == "FAIL" and "this project may use" in detail and DEMO_API_HOST in detail
    refused = admin_client.post(f"/api/v1/tests/{project['test']}/runs")
    assert refused.status_code == 422

    # Another project is not touched by it.
    assert _checks(admin_client, str(DEMO_TEST_ID))["TARGET_ALLOWED"][0] == "PASS"

    # What the organisation takes back, a project no longer has, although it is still
    # listed there; and that must not be in the way of another change.
    admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST]})
    assert admin_client.get(path).json()["effectiveTargets"] == []
    kept = admin_client.put(path, json={"targets": ["api.example.com"], "maxVirtualUsers": 5})
    assert kept.status_code == 200, kept.text


def test_a_project_without_targets_can_be_made_to_have_none(
    admin_client: httpx.Client, project: dict[str, Any]
) -> None:
    admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST], "projectsNeedTargets": True})
    path = f"{project['path']}/limits"
    assert admin_client.get(path).json()["effectiveTargets"] == []
    assert _checks(admin_client, project["test"])["TARGET_ALLOWED"][0] == "FAIL"
    given = admin_client.put(path, json={"targets": [DEMO_API_HOST]}).json()
    assert given["effectiveTargets"] == [DEMO_API_HOST]
    assert _checks(admin_client, project["test"])["TARGET_ALLOWED"][0] == "PASS"


def test_too_long_or_too_many_does_not_start_and_says_both_figures(
    admin_client: httpx.Client, project: dict[str, Any]
) -> None:
    path = f"{project['path']}/limits"
    admin_client.put(path, json={"maxVirtualUsers": 1, "maxDurationSeconds": 59})
    status, detail = _checks(admin_client, project["test"])["LIMITS"]
    assert status == "FAIL"
    assert "lasts 60 seconds; this project may run one for 59" in detail
    assert "asks for 2 virtual users; this project may have 1 at once" in detail

    admin_client.put(path, json={})
    admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST], "maxDurationSeconds": 30})
    status, detail = _checks(admin_client, project["test"])["LIMITS"]
    assert status == "FAIL" and "the organisation may run one for 30" in detail
    # A client that knows only of targets does not lift it.
    kept = admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST]}).json()
    assert kept["maxDurationSeconds"] == 30


@pytest.mark.parametrize("whose", ["project", "organisation"])
def test_users_are_counted_over_runs_and_two_at_once_cannot_both_have_the_last(
    admin_client: httpx.Client, project: dict[str, Any], whose: str
) -> None:
    admin_client.post("/api/v1/runs/cancel-all")
    if whose == "project":
        admin_client.put(f"{project['path']}/limits", json={"maxVirtualUsers": 3})
    else:
        admin_client.put(POLICY, json={"allowlist": [DEMO_API_HOST], "maxVirtualUsers": 3})

    def start(_: int) -> httpx.Response:
        with httpx.Client(
            base_url=admin_client.base_url, headers=admin_client.headers, timeout=60
        ) as client:
            return client.post(f"/api/v1/tests/{project['test']}/runs")

    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(start, range(4)))
    assert sorted(answer.status_code for answer in answers) == [201, 422, 422, 422]
    again = admin_client.post(f"/api/v1/tests/{project['test']}/runs")
    assert "2 are running" in again.text


def test_one_request_ends_every_run_and_can_be_repeated(
    admin_client: httpx.Client, viewer_client: httpx.Client, project: dict[str, Any]
) -> None:
    started = [
        admin_client.post(f"/api/v1/tests/{project['test']}/runs").json()["id"] for _ in range(2)
    ]
    assert viewer_client.post("/api/v1/runs/cancel-all").status_code == 403
    ended = admin_client.post("/api/v1/runs/cancel-all")
    assert ended.status_code == 200, ended.text
    assert set(started) <= set(ended.json()["cancelled"])
    for run_id in started:
        assert admin_client.get(f"/api/v1/runs/{run_id}").json()["status"] == "CANCELLED"
    assert admin_client.post("/api/v1/runs/cancel-all").json() == {"cancelled": [], "left": 0}


def test_who_is_limited_cannot_lift_it(
    admin_client: httpx.Client, viewer_client: httpx.Client, project: dict[str, Any]
) -> None:
    path = f"{project['path']}/limits"
    email = f"engineer-{uuid.uuid4().hex[:8]}@example.com"
    invited = admin_client.post(
        "/api/v1/users", json={"email": email, "name": "E", "orgRole": "PERFORMANCE_ENGINEER"}
    ).json()
    with httpx.Client(base_url=admin_client.base_url, timeout=30) as engineer:
        token = engineer.post(
            "/api/v1/auth/login", json={"email": email, "password": invited["temporaryPassword"]}
        ).json()["accessToken"]
        engineer.headers["Authorization"] = f"Bearer {token}"
        assert engineer.get(path).status_code == 200
        assert engineer.put(path, json={}).status_code == 403
        # Nor by the way a project is otherwise changed.
        engineer.patch(project["path"], json={"name": "Renamed", "maxVirtualUsers": 9})
    assert viewer_client.get(path).status_code == 200
    assert viewer_client.put(path, json={}).status_code == 403
    assert admin_client.get(path).json()["maxVirtualUsers"] is None

    admin_client.put(path, json={"maxVirtualUsers": 7})
    said = admin_client.get("/api/v1/audit-logs", params={"limit": 20}).json()["items"]
    entry = next(item for item in said if item["action"] == "project.limits_updated")
    assert entry["metadata"]["before"]["maxVirtualUsers"] is None
    assert entry["metadata"]["after"]["maxVirtualUsers"] == 7


def test_what_is_not_a_limit_is_refused(
    admin_client: httpx.Client, project: dict[str, Any]
) -> None:
    path = f"{project['path']}/limits"
    for body in (
        {"maxVirtualUsers": 0},
        {"maxDurationSeconds": 10**12},
        {"targets": ["169.254.169.254"]},
        {"maxVirtualUser": 5},
    ):
        assert admin_client.put(path, json=body).status_code == 422, body
    assert admin_client.get(f"/api/v1/projects/{uuid.uuid4()}/limits").status_code == 404
