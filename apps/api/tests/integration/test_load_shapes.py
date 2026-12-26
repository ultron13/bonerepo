"""New users at a rate, against a page that answers nobody for ten seconds of thirty."""

import asyncio
import csv
import io
import json
import uuid
from collections import Counter
from typing import Any

import httpx
import pytest
import websockets

from plimsoll_api.security.tokens import issue_agent_token
from tests.integration.test_agent_channel import _open
from tests.integration.test_run_execution import TERMINAL, _await_status

pytestmark = pytest.mark.integration

RATE = 50


def _test(
    client: httpx.Client,
    stages: list[dict[str, Any]] | None,
    *,
    users: int,
    each: int,
    ref: str = "arrivals",
) -> str:
    pool = client.post(
        "/api/v1/generator-pools",
        json={
            "name": f"rate-{uuid.uuid4().hex[:8]}",
            "runtime": "docker",
            "config": {"image": "ghcr.io/ultron13/generator:dev", "cpuLimit": 1},
            "maxGenerators": 5,
            "maxVusPerGenerator": each,
        },
    ).json()["id"]
    project = client.post(
        "/api/v1/projects",
        json={"name": "Rates", "projectKey": f"R{uuid.uuid4().hex[:8].upper()}"},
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
            "name": "Rates",
            "configuration": {
                "virtualUsers": users,
                "durationSeconds": sum(stage["seconds"] for stage in stages) if stages else 20,
                "generatorPoolId": pool,
                "arrivals": stages,
            },
            "plans": [{"scriptRepoId": repo, "virtualUsers": users, "executionOrder": 1}],
            "slaRules": [],
        },
    )
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


def _run(client: httpx.Client, test_id: str) -> dict[str, Any]:
    started = client.post(f"/api/v1/tests/{test_id}/runs")
    assert started.status_code in (201, 202), started.text
    return _await_status(client, started.json()["id"], TERMINAL, timeout=300)


def _engine_said(client: httpx.Client, run_id: str) -> str:
    """The engine's own log, for whoever reads why this failed."""
    answer = client.get(
        f"/api/v1/runs/{run_id}/artifacts/jmeter.log",
        params={"generator": 0},
        headers={"accept": "application/json"},
    )
    return httpx.get(answer.json()["url"]).text[-6000:] if answer.is_success else answer.text


def _wired(client: httpx.Client, test_id: str) -> tuple[str, str]:
    checks = client.post(f"/api/v1/tests/{test_id}/validate").json()["checks"]
    [check] = [item for item in checks if item["code"] == "WORKLOAD_WIRED"]
    return check["status"], check["detail"]


def test_a_stall_does_not_stop_the_load_and_is_in_the_results(admin_client: httpx.Client) -> None:
    """What a number of users cannot show: each of them would wait, and send nothing."""
    test_id = _test(admin_client, [{"seconds": 45, "perSecond": RATE}], users=1400, each=700)
    assert "at 50 a second" in _wired(admin_client, test_id)[1]
    ended = _run(admin_client, test_id)
    assert ended["status"] == "COMPLETED", (ended, _engine_said(admin_client, ended["id"]))

    began: Counter[int] = Counter()
    failed = 0
    for generator in range(2):
        link = admin_client.get(
            f"/api/v1/runs/{ended['id']}/artifacts/results.jtl",
            params={"generator": generator},
            headers={"accept": "application/json"},
        ).json()["url"]
        for row in csv.DictReader(io.StringIO(httpx.get(link).text)):
            if row["label"] == "Browse":
                began[int(row["timeStamp"]) // 1000] += 1
                failed += row["success"] != "true"
    # Every one of them, and whoever waited at the end was waited for.
    assert sum(began.values()) == RATE * 45
    assert failed == 0
    # In every five seconds of it, the stall's too. The first and last are not whole.
    first, last = min(began), max(began)
    for start in range(first + 3, last - 7, 5):
        sent = sum(began[second] for second in range(start, start + 5))
        assert sent == pytest.approx(RATE * 5, rel=0.3), (start - first, sorted(began.items()))

    results = admin_client.get(f"/api/v1/runs/{ended['id']}/metrics").json()
    [browse] = [item for item in results["transactions"] if item["transaction"] == "Browse"]
    assert browse["p99"] > 8000
    assert browse["p50"] < 8000


def test_more_users_at_once_than_allowed_stop_the_run(admin_client: httpx.Client) -> None:
    test_id = _test(admin_client, [{"seconds": 60, "perSecond": RATE}], users=100, each=100)
    ended = _run(admin_client, test_id)
    assert ended["status"] == "FAILED", ended
    assert "more users were under way at once than the test allows" in json.dumps(ended), (
        _engine_said(admin_client, ended["id"])
    )


def test_a_plan_and_a_test_that_do_not_agree_do_not_start(admin_client: httpx.Client) -> None:
    rate = [{"seconds": 20, "perSecond": 5}]
    status, said = _wired(admin_client, _test(admin_client, rate, users=5, each=5, ref="main"))
    assert status == "FAIL"
    assert "Use an Open Model Thread Group" in said
    status, said = _wired(admin_client, _test(admin_client, None, users=5, each=5))
    assert status == "FAIL"
    assert "Give the test a rate" in said


async def test_each_generator_is_told_its_part_and_an_old_one_is_refused(
    admin_client: httpx.Client, admin_org: uuid.UUID
) -> None:
    """An image from before this would run the plan with no schedule, and say nothing."""
    test_id = await asyncio.to_thread(
        _test, admin_client, [{"seconds": 20, "perSecond": 6}], users=3, each=1
    )
    started = await asyncio.to_thread(admin_client.post, f"/api/v1/tests/{test_id}/runs")
    run_id = uuid.UUID(started.json()["id"])
    register = {"type": "register", "ordinal": 0, "version": "0.1.4"}
    try:
        token = issue_agent_token(run_id, ordinal=0, org_id=admin_org, ttl_seconds=300)
        socket = await _open(run_id, token)
        await socket.send(json.dumps({**register, "supports": ["sends-arrivals"]}))
        told = json.loads(await socket.recv())
        assert told["arrivals"] == [{"seconds": 20, "perSecond": 2.0, "ramped": False}]
        await socket.close()

        socket = await _open(run_id, token)
        await socket.send(json.dumps(register))
        with pytest.raises(websockets.ConnectionClosed, match="4404"):
            await socket.recv()
        said = await asyncio.to_thread(admin_client.get, f"/api/v1/runs/{run_id}/status")
        details = [generator["detail"] or "" for generator in said.json()["generators"]]
        assert any("too old to send a rate" in detail for detail in details), details
    finally:
        await asyncio.to_thread(admin_client.post, f"/api/v1/runs/{run_id}/cancel")
