"""A new install's first run, over the API, as an operator would do it.

INSTANCE_TOKEN=... python journey.py http://localhost:18000
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from typing import Any

import httpx

DEADLINE_SECONDS = 420
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}
GENERATORS = 2


def main(base_url: str) -> int:
    client = httpx.Client(base_url=base_url, timeout=60)

    def call(method: str, path: str, **body: Any) -> Any:
        response = client.request(method, f"/api/v1/{path}", json=body or None)
        if response.is_error:
            raise SystemExit(f"{method} {path}: {response.status_code} {response.text}")
        return response.json()

    slug = f"chart-{uuid.uuid4().hex[:8]}"
    email = f"admin@{slug}.example.com"
    client.headers["Authorization"] = f"Bearer {os.environ['INSTANCE_TOKEN']}"
    created = call(
        "POST", "organizations", name="Chart test", slug=slug, adminEmail=email, adminName="Admin"
    )
    del client.headers["Authorization"]
    signed_in = call(
        "POST",
        "auth/login",
        email=email,
        password=created["adminTemporaryPassword"],
        newPassword=f"own-{uuid.uuid4().hex}",
    )
    client.headers["Authorization"] = f"Bearer {signed_in['accessToken']}"

    # The Service's name, and the pod's address behind it: a cluster's network sees
    # only the second.
    call("PUT", "target-policy", allowlist=["demo-target", f"{os.environ['DEMO_ADDRESS']}/32"])
    for name, secret in (("API_HOST", "demo-target"), ("API_TOKEN", "not-a-real-token")):
        call("POST", "credentials", name=name, kind="VARIABLE", secret=secret)
    pool = call(
        "POST",
        "generator-pools",
        name="cluster",
        runtime="kubernetes",
        config={
            "image": "ghcr.io/ultron13/plimsoll-generator:chart-test",
            "cpuLimit": 0.5,
            "memoryLimit": "1g",
        },
        maxGenerators=GENERATORS,
        maxVusPerGenerator=5,
    )
    project = call("POST", "projects", name="Chart", projectKey="CHART")
    repo = call(
        "POST",
        f"projects/{project['id']}/script-repos",
        name="Plan",
        repoUrl="http://script-fixture.backing.svc/public/plans.git",
        planPath="perf/checkout.jmx",
    )
    test = call(
        "POST",
        f"projects/{project['id']}/tests",
        name="First run",
        configuration={
            "virtualUsers": 5 * GENERATORS,
            "durationSeconds": 45,
            "rampUpSeconds": 5,
            "generatorPoolId": pool["id"],
        },
        plans=[{"scriptRepoId": repo["id"], "virtualUsers": 5 * GENERATORS}],
        # Loose on purpose. This asks whether the chart works, not how fast a
        # cluster inside a build machine is.
        slaRules=[
            {"name": "answers", "metric": "p95", "operator": "lt", "threshold": 30, "unit": "s"},
            {
                "name": "works",
                "metric": "error_rate",
                "operator": "lt",
                "threshold": 50,
                "unit": "%",
            },
        ],
    )

    run = call("POST", f"tests/{test['id']}/runs")
    deadline, last = time.monotonic() + DEADLINE_SECONDS, ""
    while run["status"] not in TERMINAL and time.monotonic() < deadline:
        time.sleep(2)
        run = call("GET", f"runs/{run['id']}")
        if run["status"] != last:
            last = run["status"]
            print(f"  {last}", flush=True)

    artifacts = call("GET", f"runs/{run['id']}/artifacts")["items"]
    metrics = call("GET", f"runs/{run['id']}/metrics")
    problems = []
    if (run["status"], run["slaResult"]) != ("COMPLETED", "PASS"):
        problems.append(f"ended {run['status']} with verdict {run['slaResult']}")
    if run["degraded"]:
        problems.append("lost capacity")
    if len({item["generator"] for item in artifacts}) != GENERATORS:
        problems.append(f"expected raw results from {GENERATORS} generators: {artifacts}")
    if not (metrics["overall"] or {}).get("count"):
        problems.append("recorded no samples")
    if problems:
        print(json.dumps(run["summary"], indent=2))
        print("Failed: " + "; ".join(problems), file=sys.stderr)
        return 1
    overall = metrics["overall"]
    print(f"  {overall['count']} requests, merged p95 {overall['p95']} ms, from {GENERATORS} pods")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
