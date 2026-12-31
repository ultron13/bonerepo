"""Through the front door of an install, as a browser goes: run a test, or find it again.

CA=root.crt PASSWORD=... python journey.py run|look https://localhost:8443
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import sys
import time
from typing import Any

import httpx
import websockets

TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}
DEADLINE_SECONDS = 420


class Door:
    def __init__(self, url: str) -> None:
        self.url = url
        self.trust = ssl.create_default_context(cafile=os.environ["CA"])
        self.client = httpx.Client(base_url=url, timeout=60, verify=self.trust)
        account = {"email": "admin@example.com", "password": os.environ["PASSWORD"]}
        if "NEW_PASSWORD" in os.environ:
            account["newPassword"] = os.environ["NEW_PASSWORD"]
        self.token = str(self.call("POST", "auth/login", **account)["accessToken"])
        self.client.headers["Authorization"] = f"Bearer {self.token}"

    def call(self, method: str, path: str, **body: Any) -> Any:
        response = self.client.request(method, f"/api/v1/{path}", json=body or None)
        if response.is_error:
            raise SystemExit(f"{method} {path}: {response.status_code} {response.text}")
        return response.json()

    async def watch(self, run_id: str) -> str:
        """The first thing the live view says, from the page's own origin."""
        address = self.url.replace("https://", "wss://") + f"/ws/runs/{run_id}"
        origin = websockets.Origin(self.url)
        async with websockets.connect(address, ssl=self.trust, origin=origin) as socket:
            await socket.send(json.dumps({"type": "auth", "token": self.token}))
            return str(json.loads(await asyncio.wait_for(socket.recv(), 15))["type"])


def look(door: Door) -> None:
    """What was there is there, with its files."""
    page = door.client.get("/")
    assert page.status_code == 200, page.text
    assert "<html" in page.text
    runs = door.call("GET", "runs")["items"]
    assert [(run["status"], run["slaResult"]) for run in runs] == [("COMPLETED", "PASS")], runs
    # A secret that only the key in the settings can open is used by the check of a test.
    checked = door.call("POST", f"tests/{runs[0]['performanceTestId']}/validate")
    assert checked["ok"], checked
    files = door.call("GET", f"runs/{runs[0]['id']}/artifacts")["items"]
    assert files, "no files"
    with httpx.Client(verify=door.trust, timeout=60) as anybody:
        for item in files:
            path = f"/api/v1/runs/{runs[0]['id']}/artifacts/{item['name']}"
            asked = door.client.get(
                path,
                params={"generator": item["generator"]},
                headers={"accept": "application/json"},
            )
            link = str(asked.raise_for_status().json()["url"])
            assert link.startswith(door.url), link
            got = anybody.get(link)
            assert got.status_code == 200, (link, got.status_code, got.text[:300])
            assert got.content
            # Signed for this file, and to read it.
            assert anybody.put(link, content=b"x").status_code == 405
            assert anybody.get(link.split("?")[0]).status_code == 403
    print(f"  one run, {len(files)} files, all downloaded")


def run(door: Door) -> None:
    door.call("PUT", "target-policy", allowlist=["demo-target"])
    for name, secret in (("API_HOST", "demo-target"), ("API_TOKEN", "not-a-real-token")):
        door.call("POST", "credentials", name=name, kind="VARIABLE", secret=secret)
    (pool,) = door.call("GET", "generator-pools")["items"]
    project = door.call("POST", "projects", name="Shop", projectKey="SHOP")
    repo = door.call(
        "POST",
        f"projects/{project['id']}/script-repos",
        name="Plan",
        repoUrl="http://git.lan/public/plans.git",
        planPath="perf/checkout.jmx",
    )
    # Loose on purpose: whether it works, and not how fast this machine is.
    limits = [
        {"name": "answers", "metric": "p95", "operator": "lt", "threshold": 30, "unit": "s"},
        {"name": "works", "metric": "error_rate", "operator": "lt", "threshold": 50, "unit": "%"},
    ]
    test = door.call(
        "POST",
        f"projects/{project['id']}/tests",
        name="First run",
        configuration={
            "virtualUsers": 5,
            "durationSeconds": 20,
            "rampUpSeconds": 2,
            "generatorPoolId": pool["id"],
        },
        plans=[{"scriptRepoId": repo["id"], "virtualUsers": 5}],
        slaRules=limits,
    )
    found = door.call("POST", f"tests/{test['id']}/runs")
    assert asyncio.run(door.watch(found["id"])) == "run.status"
    deadline = time.monotonic() + DEADLINE_SECONDS
    last = ""
    while found["status"] not in TERMINAL and time.monotonic() < deadline:
        time.sleep(2)
        found = door.call("GET", f"runs/{found['id']}")
        if found["status"] != last:
            last = found["status"]
            print(f"  {last}", flush=True)
    overall = door.call("GET", f"runs/{found['id']}/metrics")["overall"]
    if (found["status"], found["slaResult"]) != ("COMPLETED", "PASS") or not overall:
        raise SystemExit(json.dumps(found["summary"], indent=2))
    print(f"  {overall['count']} requests, p95 {overall['p95']} ms")
    look(door)


if __name__ == "__main__":
    what, where = sys.argv[1:]
    {"run": run, "look": look}[what](Door(where))
