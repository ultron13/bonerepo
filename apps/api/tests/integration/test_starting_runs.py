"""Starting a run is the one request with consequences elsewhere."""

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx
import pytest

from plimsoll_api.seed import DEMO_TEST_ID
from tests.integration.test_run_execution import _short_test

pytestmark = pytest.mark.integration

PATH = f"/api/v1/tests/{DEMO_TEST_ID}/runs"


@pytest.fixture
def started(admin_client: httpx.Client) -> Iterator[list[str]]:
    runs: list[str] = []
    yield runs
    for run_id in set(runs):
        admin_client.post(f"/api/v1/runs/{run_id}/cancel")


def _start(client: httpx.Client, key: str, path: str = PATH) -> httpx.Response:
    return client.post(path, headers={"Idempotency-Key": key})


def test_a_retried_request_starts_one_run(admin_client: httpx.Client, started: list[str]) -> None:
    """A pipeline step that timed out and ran again must not load somebody's
    system twice."""
    key = f"build-{uuid.uuid4()}"
    first, second = _start(admin_client, key), _start(admin_client, key)
    started += [first.json()["id"], second.json()["id"]]
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()


def test_the_same_key_for_something_else_is_a_mistake(
    admin_client: httpx.Client, started: list[str]
) -> None:
    key = f"build-{uuid.uuid4()}"
    started.append(_start(admin_client, key).json()["id"])
    other = _start(admin_client, key, f"/api/v1/tests/{_short_test(admin_client)}/runs")
    assert other.status_code == 409
    assert other.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    # Of a test that is not there, or not theirs to see, nothing is said about the key.
    assert _start(admin_client, key, f"/api/v1/tests/{uuid.uuid4()}/runs").status_code == 404


def test_a_refused_request_does_not_use_up_its_key(admin_client: httpx.Client) -> None:
    key, path = f"build-{uuid.uuid4()}", f"/api/v1/tests/{uuid.uuid4()}/runs"
    assert _start(admin_client, key, path).status_code == 404
    assert _start(admin_client, key, path).status_code == 404


def test_two_runs_are_not_given_the_same_generator(
    admin_client: httpx.Client, started: list[str]
) -> None:
    """Each preflight saw one free generator. Only one of them can have it."""
    demo: dict[str, Any] = admin_client.get(f"/api/v1/tests/{DEMO_TEST_ID}").json()
    pool = admin_client.get(
        f"/api/v1/generator-pools/{demo['configuration']['generatorPoolId']}"
    ).json()
    small = admin_client.post(
        "/api/v1/generator-pools",
        json={
            "name": f"one-{uuid.uuid4().hex[:8]}",
            "runtime": pool["runtime"],
            "config": pool["config"],
            "maxGenerators": 1,
            "maxVusPerGenerator": 500,
        },
    ).json()
    test = admin_client.post(
        f"/api/v1/projects/{demo['projectId']}/tests",
        json={
            "name": f"Contended {uuid.uuid4().hex[:8]}",
            "configuration": {**demo["configuration"], "generatorPoolId": small["id"]},
            "plans": demo["plans"],
        },
    ).json()

    def start(_: int) -> httpx.Response:
        return httpx.post(
            f"{admin_client.base_url}/api/v1/tests/{test['id']}/runs".replace("//api", "/api"),
            headers=dict(admin_client.headers),
            timeout=60,
        )

    with ThreadPoolExecutor(4) as pool_of_threads:
        responses = list(pool_of_threads.map(start, range(4)))
    started += [r.json()["id"] for r in responses if r.status_code == 201]
    assert sorted(r.status_code for r in responses) == [201, 422, 422, 422]


def test_a_credential_goes_to_one_host(admin_client: httpx.Client) -> None:
    """Attached to a repository somewhere else, it would be sent there."""
    project = admin_client.get(f"/api/v1/tests/{DEMO_TEST_ID}").json()["projectId"]
    credential = admin_client.post(
        "/api/v1/credentials",
        json={"name": f"token-{uuid.uuid4().hex[:8]}", "kind": "GIT_TOKEN", "secret": "s3cret"},
    ).json()

    def attach(url: str) -> httpx.Response:
        return admin_client.post(
            f"/api/v1/projects/{project}/script-repos",
            json={
                "name": f"repo-{uuid.uuid4().hex[:8]}",
                "repoUrl": url,
                "planPath": "perf/checkout.jmx",
                "credentialId": credential["id"],
            },
        )

    assert attach("https://git.example.com/a.git").status_code == 201
    assert attach("https://git.example.com/b.git").status_code == 201
    refused = attach("https://attacker.example/a.git")
    assert refused.status_code == 422
    assert "git.example.com" in refused.json()["error"]["message"]


@pytest.mark.parametrize(
    "change",
    [
        {"repoUrl": "https://user:secret@git.example.com/a.git"},
        {"repoUrl": "http://script-fixture/a b.git"},
        {"planPath": "../../etc/passwd"},
        {"planPath": "/etc/passwd"},
        {"defaultRef": "--upload-pack=x"},
    ],
)
def test_a_repository_that_points_somewhere_odd_is_refused(
    admin_client: httpx.Client, change: dict[str, str]
) -> None:
    project = admin_client.get(f"/api/v1/tests/{DEMO_TEST_ID}").json()["projectId"]
    body = {
        "name": "odd",
        "repoUrl": "https://git.example.com/a.git",
        "planPath": "perf/checkout.jmx",
        **change,
    }
    response = admin_client.post(f"/api/v1/projects/{project}/script-repos", json=body)
    assert response.status_code == 422, response.text
    assert "secret" not in response.text


def test_a_run_of_the_commit_somebody_asked_for(
    admin_client: httpx.Client, started: list[str]
) -> None:
    """The branch the test names, and another one, and who may choose."""
    test_id = _short_test(admin_client)
    start = f"/api/v1/tests/{test_id}/runs"
    refused = admin_client.post(start, json={"ref": "failing"})
    assert refused.status_code == 422, refused.text
    assert "does not let a run choose" in refused.json()["error"]["message"]

    test = admin_client.get(f"/api/v1/tests/{test_id}").json()
    assert test["configuration"]["allowRunRef"] is False
    allowed = admin_client.patch(
        f"/api/v1/tests/{test_id}",
        json={
            "version": test["version"],
            "configuration": {**test["configuration"], "allowRunRef": True},
        },
    )
    assert allowed.status_code == 200, allowed.text

    # By name, then by the commit that name meant.
    key = {"Idempotency-Key": uuid.uuid4().hex}
    named = admin_client.post(start, json={"ref": "failing"}, headers=key).json()
    started.append(named["id"])
    [plan] = named["configurationSnapshot"]["plans"]
    assert plan["ref"] == "failing"
    default = admin_client.post(start).json()
    started.append(default["id"])
    [usual] = default["configurationSnapshot"]["plans"]
    assert (usual["ref"], usual["commitSha"] != plan["commitSha"]) == ("main", True)
    exact = admin_client.post(start, json={"ref": plan["commitSha"]}).json()
    started.append(exact["id"])
    assert exact["configurationSnapshot"]["plans"][0]["commitSha"] == plan["commitSha"]

    # One key is one request, and which commit is part of the request.
    again = admin_client.post(start, json={"ref": "failing"}, headers=key).json()
    assert again["id"] == named["id"]
    assert admin_client.post(start, json={"ref": "main"}, headers=key).status_code == 409
    assert admin_client.post(start, json={"reff": "main"}).status_code == 422
