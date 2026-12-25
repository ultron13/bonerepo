"""Results from Plimsoll, in InfluxDB, on a Grafana dashboard.

python trial.py prepare    send them there
python trial.py prove      run a test, and check that the numbers are the same
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

PLIMSOLL = os.environ.get("PLIMSOLL_TEST_API_URL", "http://localhost:8000")
GRAFANA = os.environ.get("GRAFANA_URL", "http://localhost:3001")
DASHBOARD = Path(__file__).parents[2] / "examples/grafana/plimsoll.json"
# The published ones, of the development stack.
DEMO_PASSWORD = "plimsoll-demo-password"  # noqa: S105
DESTINATIONS = [
    {
        "name": "influxdb1",
        "url": "http://influxdb1:8086/write?db=jmeter",
        "token": "plimsoll:plimsoll-dev-password",
    },
    {
        "name": "influxdb2",
        "url": "http://influxdb2:8086/api/v2/write?org=team&bucket=jmeter",
        "token": "plimsoll-dev-token",
    },
]


def plimsoll() -> Callable[..., Any]:
    client = httpx.Client(base_url=PLIMSOLL, timeout=60)

    def call(method: str, path: str, **body: Any) -> Any:
        response = client.request(method, f"/api/v1/{path}", json=body or None)
        if response.is_error:
            raise SystemExit(f"{method} {path}: {response.status_code} {response.text}")
        return response.json()

    signed_in = call("POST", "auth/login", email="admin@demo.plimsoll.dev", password=DEMO_PASSWORD)
    client.headers["Authorization"] = f"Bearer {signed_in['accessToken']}"
    return call


def prepare() -> None:
    call = plimsoll()
    there = {item["name"] for item in call("GET", "result-destinations")["items"]}
    for destination in DESTINATIONS:
        if destination["name"] not in there:
            call("POST", "result-destinations", **destination)


def check(what: str, held: object, detail: object = "") -> None:
    if not held:
        raise SystemExit(f"  FAILED   {what}\n{detail}")
    print(f"  ok       {what}", flush=True)


def ask(source: str, targets: list[dict[str, Any]]) -> list[tuple[dict[str, str], list[Any]]]:
    """Through Grafana, as a panel does. One entry a series: its labels, its values."""
    queries = [
        {
            **target,
            "datasource": {"type": "influxdb", "uid": source},
            "intervalMs": 5000,
            "maxDataPoints": 1000,
        }
        for target in targets
    ]
    answer = httpx.post(
        f"{GRAFANA}/api/ds/query",
        json={"queries": queries, "from": "now-30m", "to": "now"},
        timeout=30,
    )
    if answer.is_error:
        raise SystemExit(f"Grafana: {answer.status_code} {answer.text}")
    found = []
    for result in answer.json()["results"].values():
        for frame in result.get("frames", []):
            values = frame["data"]["values"]
            if values and values[0]:
                found.append((frame["schema"]["fields"][-1].get("labels") or {}, values[-1]))
    return found


def total(source: str, field: str, where: str) -> float:
    query = f'SELECT sum("{field}") FROM "jmeter" WHERE {where} AND $timeFilter'  # noqa: S608
    found = ask(source, [{"refId": "A", "rawQuery": True, "query": query}])
    return float(sum(value for _, values in found for value in values if value is not None))


def prove() -> None:
    call = plimsoll()
    [demo] = [t for p in call("GET", "projects")["items"] if p["projectKey"] == "DEMO"
              for t in call("GET", f"projects/{p['id']}/tests")["items"]][:1]  # fmt: skip
    run = call("POST", f"tests/{demo['id']}/runs")
    number, name = run["runNumber"], demo["name"]
    live = False
    while run["status"] not in {"COMPLETED", "FAILED", "CANCELLED"}:
        time.sleep(3)
        run = call("GET", f"runs/{run['id']}")
        if run["status"] == "RUNNING" and not live:
            live = total("influxdb2", "count", f"\"run\" = '{number}'") > 0
    check("the test ran", run["status"] == "COMPLETED", run["summary"])
    check("its results arrived while it was running", live)

    result = call("GET", f"runs/{run['id']}/metrics")
    where = f"\"application\" = '{name}' AND \"run\" = '{number}' AND \"statut\" = 'all'"
    for source in ("influxdb1", "influxdb2"):
        deadline = time.monotonic() + 90
        while True:
            seen = total(source, "count", f"{where} AND \"transaction\" = 'all'")
            if seen == result["totalSamples"] or time.monotonic() > deadline:
                break
            time.sleep(3)
        check(f"{source} has every request", seen == result["totalSamples"], (seen, result))
        for one in result["transactions"]:
            mine = f"{where} AND \"transaction\" = '{one['transaction']}'"
            check(
                f"{source} agrees about {one['transaction']}",
                (total(source, "count", mine), total(source, "countError", mine))
                == (one["count"], one["errorCount"]),
            )

    # The dashboard people import, and not only its data.
    stored = httpx.get(f"{GRAFANA}/api/dashboards/uid/plimsoll-runs", timeout=30)
    check("Grafana has the dashboard", stored.status_code == 200, stored.text)
    for panel in json.loads(DASHBOARD.read_text())["panels"]:
        targets = [
            {
                **target,
                "query": target["query"].replace("$test", name).replace("$run", str(number)),
            }
            for target in panel["targets"]
        ]
        found = ask("influxdb2", targets)
        check(f"panel: {panel['title']}", found and all(any(v is not None for v in vs)
              for _, vs in found), found)  # fmt: skip
    for destination in call("GET", "result-destinations")["items"]:
        check(f"{destination['name']} is said to work", destination["lastError"] is None)


if __name__ == "__main__":
    {"prepare": prepare, "prove": prove}[sys.argv[1]]()
