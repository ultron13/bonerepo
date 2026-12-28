"""What JMeter leaves out of its results must not make a run look better than it was."""

import json
import uuid
from typing import Any

import httpx
import pytest

from plimsoll_api.security.tokens import issue_agent_token
from tests.integration.test_agent_channel import _open
from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

# ruff: noqa: ASYNC212 - the client blocks, and nothing else here waits for it.
pytestmark = pytest.mark.integration

RULES = [
    {"name": "Errors", "metric": "error_rate", "operator": "lt", "threshold": 10, "unit": "%"},
    {"name": "p95", "metric": "p95", "operator": "lt", "threshold": 30, "unit": "s"},
]


def _of(client: httpx.Client, branch: str) -> str:
    test_id = _short_test(client, seconds=10, rules=RULES)
    test = client.get(f"/api/v1/tests/{test_id}").json()
    plans = [{**test["plans"][0], "pinnedRef": branch}]
    # Nothing but the verdict is to end it.
    configuration = {**test["configuration"], "stopOnErrorsPercent": None}
    changed = client.patch(
        f"/api/v1/tests/{test_id}",
        json={"version": test["version"], "plans": plans, "configuration": configuration},
    )
    assert changed.status_code == 200, changed.text
    return test_id


def _ended(client: httpx.Client, test_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    started = client.post(f"/api/v1/tests/{test_id}/runs")
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    assert _await_status(client, run_id, TERMINAL, timeout=240)["status"] == "COMPLETED"
    return (
        client.get(f"/api/v1/runs/{run_id}").json(),
        client.get(f"/api/v1/runs/{run_id}/metrics").json(),
    )


def test_a_transaction_that_stands_for_its_requests_is_judged(admin_client: httpx.Client) -> None:
    """It fails every time, and the request beside it never does."""
    run, results = _ended(admin_client, _of(admin_client, "parent"))
    counted = {item["transaction"]: item for item in results["transactions"]}
    assert set(counted) == {"Checkout journey", "Home"}, "JMeter lists what is in it after all"
    journey, home = counted["Checkout journey"], counted["Home"]
    assert journey["errorCount"] == journey["count"] > 0 and not journey["controller"]
    assert results["overall"]["count"] == journey["count"] + home["count"]
    assert results["overall"]["errorRate"] > 0.3
    assert run["slaResult"] == "FAIL"
    faults = admin_client.get(f"/api/v1/runs/{run['id']}/errors").json()["items"]
    assert [item["transaction"] for item in faults] == ["Checkout journey"]


def test_a_target_that_stops_answering_does_not_pass(admin_client: httpx.Client) -> None:
    """Every request that was answered was fast and right. The rest are in no result."""
    run, results = _ended(admin_client, _of(admin_client, "hanging"))
    assert results["overall"]["count"] > 0 and results["overall"]["errorCount"] == 0
    assert run["slaResult"] == "FAIL"
    first, *own = run["summary"]["sla"]["rules"]
    assert (first["name"], first["verdict"]) == ("Everybody got an answer", "FAIL")
    assert "response timeout" in first["detail"]
    # What it was made to keep it kept, and that is said as well.
    assert {rule["verdict"] for rule in own} == {"PASS"}
    refused = admin_client.put(
        f"/api/v1/tests/{run['performanceTestId']}/baseline", json={"runId": run["id"]}
    )
    assert refused.status_code == 422 and "never answered" in refused.text


async def test_a_generator_that_would_leave_them_out_is_refused(
    admin_client: httpx.Client, admin_org: uuid.UUID
) -> None:
    run = admin_client.post(f"/api/v1/tests/{_of(admin_client, 'parent')}/runs").json()
    assert run["configurationSnapshot"]["plans"][0]["parentTransactions"] is True
    token = issue_agent_token(uuid.UUID(run["id"]), ordinal=0, org_id=admin_org, ttl_seconds=300)
    try:
        async with await _open(uuid.UUID(run["id"]), token) as socket:
            supports = ["shares-data", "sends-arrivals", "checks-plans"]
            await socket.send(json.dumps({"type": "register", "ordinal": 0, "supports": supports}))
            await socket.wait_closed()
            assert socket.close_code == 4404
    finally:
        admin_client.post(f"/api/v1/runs/{run['id']}/cancel")
