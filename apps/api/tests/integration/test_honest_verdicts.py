"""What JMeter leaves out of its results must not make a run look better than it was."""

from typing import Any

import httpx
import pytest

from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test

pytestmark = pytest.mark.integration

RULES = [
    {"name": "Errors", "metric": "error_rate", "operator": "lt", "threshold": 10, "unit": "%"},
    {"name": "p95", "metric": "p95", "operator": "lt", "threshold": 30, "unit": "s"},
]


def _of(client: httpx.Client, branch: str, *, seconds: int = 10, users: int = 2) -> str:
    test_id = _short_test(client, seconds=seconds, users=users, rules=RULES)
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


def test_what_fails_in_a_parent_transaction_is_counted_once(admin_client: httpx.Client) -> None:
    """JMeter's manual can be read as if "Generate parent sample" left the requests out. It
    writes them after the transaction. Were that to change, whatever fails in one would be in
    no error rate, and this would say so."""
    run, results = _ended(admin_client, _of(admin_client, "parent"))
    counted = {item["transaction"]: item for item in results["transactions"]}
    assert set(counted) == {"Checkout journey", "Browse", "Checkout", "Home"}
    assert counted["Checkout journey"]["controller"]
    requests = [counted[name] for name in ("Browse", "Checkout", "Home")]
    assert not any(item["controller"] for item in requests)
    # One of the three fails, every time.
    assert counted["Checkout"]["errorCount"] == counted["Checkout"]["count"] > 0
    assert results["overall"]["count"] == sum(item["count"] for item in requests)
    assert results["overall"]["errorRate"] == pytest.approx(1 / 3, abs=0.08)
    assert run["slaResult"] == "FAIL"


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


def test_the_steps_of_a_request_are_not_requests(admin_client: httpx.Client) -> None:
    """JMeter writes where a request was sent on to, and what a page consists of, as results
    of their own: "Browse-0", "Browse-1". The request itself has their time and their fate."""
    _run, results = _ended(admin_client, _of(admin_client, "nested"))
    counted = {
        item["transaction"]: (item["count"], item["errorCount"], item["controller"])
        for item in results["transactions"]
    }
    assert set(counted) == {"Checkout journey", "Browse", "Checkout"}, counted
    browse, checkout = counted["Browse"], counted["Checkout"]
    assert browse[1] <= browse[0] / 10
    # A picture of the page is missing, every time: one failure and not two.
    assert checkout[1] == checkout[0] > 0
    assert results["overall"]["count"] == browse[0] + checkout[0]


def test_a_target_that_hangs_on_the_way_does_not_pass(admin_client: httpx.Client) -> None:
    """Ten seconds of every thirty, and then everybody has an answer. Each limit is kept: the
    time in which nothing came back is in none of them."""
    run, results = _ended(admin_client, _of(admin_client, "stalling", seconds=80))
    assert results["overall"]["p50"] < 2_000
    assert {rule["verdict"] for rule in run["summary"]["sla"]["rules"]} == {"PASS"}
    assert run["slaResult"] == "INCONCLUSIVE", run["summary"]["sla"]
    assert "Nothing came back: generator 0" in run["summary"]["sla"]["detail"]


def test_what_prepares_a_test_is_none_of_its_load(admin_client: httpx.Client) -> None:
    """One user works for twelve seconds before the five of the load do. They are not fewer
    than was asked for."""
    run, results = _ended(admin_client, _of(admin_client, "prepared", seconds=30, users=5))
    assert "Stock the shelves" in {item["transaction"] for item in results["transactions"]}
    assert run["slaResult"] == "PASS", run["summary"]["sla"]
