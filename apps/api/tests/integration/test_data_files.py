"""Eight accounts and six users on three generators, read back from what each one did."""

import asyncio
import csv
import io
import json
import uuid
from collections import defaultdict

import httpx
import pytest
import websockets

from plimsoll_api.security.tokens import issue_agent_token
from tests.integration.test_agent_channel import _open
from tests.integration.test_run_execution import TERMINAL, _await_status

pytestmark = pytest.mark.integration


def _test(client: httpx.Client, ref: str, *, users: int = 6, each: int = 2) -> str:
    pool = client.post(
        "/api/v1/generator-pools",
        json={
            "name": f"data-{uuid.uuid4().hex[:8]}",
            "runtime": "docker",
            "config": {"image": "ghcr.io/ultron13/generator:dev", "cpuLimit": 1},
            "maxGenerators": 5,
            "maxVusPerGenerator": each,
        },
    ).json()["id"]
    project = client.post(
        "/api/v1/projects",
        json={"name": "Accounts", "projectKey": f"D{uuid.uuid4().hex[:8].upper()}"},
    ).json()["id"]
    repo = client.post(
        f"/api/v1/projects/{project}/script-repos",
        json={
            "name": f"repo-{uuid.uuid4().hex[:6]}",
            "repoUrl": "http://script-fixture/public/plans.git",
            "planPath": "perf/checkout.jmx",
            "defaultRef": ref,
        },
    ).json()["id"]
    made = client.post(
        f"/api/v1/projects/{project}/tests",
        json={
            "name": "Accounts",
            "configuration": {
                "virtualUsers": users,
                "durationSeconds": 20,
                "rampUpSeconds": 1,
                "generatorPoolId": pool,
            },
            "plans": [{"scriptRepoId": repo, "virtualUsers": users, "executionOrder": 1}],
            "slaRules": [],
        },
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _data(client: httpx.Client, test_id: str) -> tuple[str, str]:
    checks = client.post(f"/api/v1/tests/{test_id}/validate").json()["checks"]
    [check] = [item for item in checks if item["code"] == "DATA_FILES"]
    return check["status"], check["detail"]


def _accounts(client: httpx.Client, ref: str) -> dict[tuple[int, str], set[str]]:
    """Who used which, by generator and thread, from the engine's own files."""
    test_id = _test(client, ref)
    run_id = client.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    ended = _await_status(client, run_id, TERMINAL, timeout=300)
    assert ended["status"] == "COMPLETED", ended
    used: dict[tuple[int, str], set[str]] = defaultdict(set)
    for generator in range(3):
        link = client.get(
            f"/api/v1/runs/{run_id}/artifacts/results.jtl",
            params={"generator": generator},
            headers={"accept": "application/json"},
        ).json()["url"]
        for row in csv.DictReader(io.StringIO(httpx.get(link, timeout=60).text)):
            if row["label"].startswith("As "):
                used[generator, row["threadName"]].add(row["label"].removeprefix("As "))
    return used


EVERYBODY = {f"user{n}" for n in range(1, 9)}


def test_every_generator_has_rows_of_its_own_and_together_all(admin_client: httpx.Client) -> None:
    used = _accounts(admin_client, "data/partitioned")
    by_generator: dict[int, set[str]] = defaultdict(set)
    for (generator, _), accounts in used.items():
        by_generator[generator] |= accounts
    assert sorted(len(accounts) for accounts in by_generator.values()) == [2, 3, 3], used
    assert set().union(*by_generator.values()) == EVERYBODY


def test_every_user_has_rows_of_its_own(admin_client: httpx.Client) -> None:
    used = _accounts(admin_client, "data/unique")
    assert len(used) == 6, used
    # Two of the six have two. Nobody has what another has.
    assert sorted(len(accounts) for accounts in used.values()) == [1, 1, 1, 1, 2, 2], used
    assert sum(len(accounts) for accounts in used.values()) == 8
    assert set().union(*used.values()) == EVERYBODY


def test_fewer_rows_than_users_does_not_start(admin_client: httpx.Client) -> None:
    test_id = _test(admin_client, "data/unique", users=9)
    assert _data(admin_client, test_id) == (
        "FAIL",
        "data/users.csv is to be unique, but it has 8 rows for 9 virtual users.",
    )
    refused = admin_client.post(f"/api/v1/tests/{test_id}/runs")
    assert refused.status_code == 422
    assert "DATA_FILES" in refused.text


@pytest.mark.parametrize(
    ("ref", "status", "said"),
    [
        ("data/sharded", "FAIL", "distribution"),
        ("broken", "FAIL", "absent at this commit"),
        ("main", "PASS", "each of the 3 generators has all of it"),
        ("data/unique", "PASS", "each user has rows of its own"),
    ],
)
def test_it_says_what_will_happen(
    admin_client: httpx.Client, ref: str, status: str, said: str
) -> None:
    found, detail = _data(admin_client, _test(admin_client, ref))
    assert found == status, detail
    assert said in detail


async def test_a_generator_that_cannot_share_out_is_not_let_in(
    admin_client: httpx.Client, admin_org: uuid.UUID
) -> None:
    """An image from before this would send every row from everywhere, and say nothing."""
    # Two users in all: one generator, so that the run is this one's to end.
    test_id = await asyncio.to_thread(_test, admin_client, "data/unique", users=2)
    started = await asyncio.to_thread(admin_client.post, f"/api/v1/tests/{test_id}/runs")
    run_id = uuid.UUID(started.json()["id"])
    try:
        token = issue_agent_token(run_id, ordinal=0, org_id=admin_org, ttl_seconds=300)
        socket = await _open(run_id, token)
        await socket.send(json.dumps({"type": "register", "ordinal": 0, "version": "0.1.4"}))
        with pytest.raises(websockets.ConnectionClosed, match="4404"):
            await socket.recv()
        said = await asyncio.to_thread(admin_client.get, f"/api/v1/runs/{run_id}/status")
        [generator] = said.json()["generators"]
        assert generator["status"] == "FAILED"
        assert "too old to share out" in generator["detail"]
    finally:
        await asyncio.to_thread(admin_client.post, f"/api/v1/runs/{run_id}/cancel")
