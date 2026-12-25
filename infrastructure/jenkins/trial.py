"""A Jenkins, a Git repository and a Plimsoll, and what they do together.

python trial.py prepare    a test for the pipeline to run; prints an API key
python trial.py prove      wait for the builds, and check what they did
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from typing import Any

import httpx

PLIMSOLL = os.environ.get("PLIMSOLL_TEST_API_URL", "http://localhost:8000")
JENKINS = os.environ.get("JENKINS_URL", "http://localhost:8090")
REPOSITORY = "http://script-fixture/public/pipeline.git"
PROJECT, TEST = "JENKINS", "Checkout"
# The published one, of the development stack.
DEMO_PASSWORD = "plimsoll-demo-password"  # noqa: S105
SCOPES = ["project.read", "test.read", "test.execute"]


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


def find_test(call: Callable[..., Any]) -> Any:
    projects = call("GET", "projects?limit=200")["items"]
    for project in projects:
        if project["projectKey"] == PROJECT:
            [test] = call("GET", f"projects/{project['id']}/tests")["items"]
            return test
    return None


def prepare() -> None:
    call = plimsoll()
    if find_test(call) is None:
        pools = call("GET", "generator-pools?limit=200")["items"]
        pool = next(item for item in pools if item["name"] == "local-docker")
        project = call("POST", "projects", name="Jenkins", projectKey=PROJECT)
        repo = call(
            "POST",
            f"projects/{project['id']}/script-repos",
            name="pipeline",
            repoUrl=REPOSITORY,
            planPath="perf/checkout.jmx",
        )
        call(
            "POST",
            f"projects/{project['id']}/tests",
            name=TEST,
            configuration={
                "virtualUsers": 2,
                "durationSeconds": 15,
                "rampUpSeconds": 1,
                "generatorPoolId": pool["id"],
                "allowRunRef": True,
            },
            plans=[{"scriptRepoId": repo["id"], "virtualUsers": 2}],
            slaRules=[
                {
                    "name": "works",
                    "metric": "error_rate",
                    "operator": "lt",
                    "threshold": 10,
                    "unit": "%",
                }
            ],
        )
    key = call(
        "POST", "api-keys", name=f"jenkins-{uuid.uuid4().hex[:6]}", scopes=SCOPES, expiresInDays=30
    )
    print(key["secret"])


class Jenkins:
    def __init__(self) -> None:
        self.client = httpx.Client(
            base_url=JENKINS, auth=("admin", os.environ["JENKINS_ADMIN_PASSWORD"]), timeout=30
        )

    def get(self, path: str) -> Any:
        """Nothing, while it is starting or the thing is not there yet."""
        try:
            response = self.client.get(f"{path}/api/json")
        except httpx.TransportError:
            return None
        return response.json() if response.status_code == 200 else None

    def post(self, path: str) -> None:
        crumb = self.get("/crumbIssuer")
        answer = self.client.post(path, headers={crumb["crumbRequestField"]: crumb["crumb"]})
        # It answers with a redirect to the page a person would see next.
        if answer.is_error:
            raise SystemExit(f"POST {path}: {answer.status_code}")

    def log(self, build: str) -> str:
        return self.client.get(f"{build}/consoleText").text

    def finished(self, job: str, branch: str, number: int, minutes: float = 10) -> Any:
        build = f"/job/{job}/job/{branch}/{number}"

        def done() -> Any:
            found = self.get(build)
            return found if found and not found["building"] else None

        return wait_for(f"{job} {branch} #{number}", done, minutes, lambda: self.explain(build))

    def explain(self, build: str) -> str:
        scan = self.client.get(f"/job/{build.split('/')[2]}/indexing/consoleText")
        return f"{scan.text[-3000:]}\n----\n{self.log(build)[-6000:]}"


def wait_for(
    what: str, look: Callable[[], Any], minutes: float, explain: Callable[[], str] = str
) -> Any:
    deadline = time.monotonic() + minutes * 60
    while time.monotonic() < deadline:
        if found := look():
            return found
        time.sleep(2)
    raise SystemExit(f"Gave up waiting for {what}.\n{explain()}")


def push(message: str) -> str:
    """Somebody pushes a commit. Returns it."""
    script = (
        "rm -rf /tmp/change && git clone -q /srv/git/public/pipeline.git /tmp/change "
        f"&& cd /tmp/change && git commit -q --allow-empty -m '{message}' && git push -q "
        "&& git rev-parse HEAD"
    )
    compose = ["docker", "compose", "-f", "infrastructure/docker/docker-compose.yml"]
    done = subprocess.run(  # noqa: S603
        [*compose, "exec", "-T", "script-fixture", "sh", "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def commit_of(build: Any) -> str:
    return next(
        str(action["lastBuiltRevision"]["SHA1"])
        for action in build["actions"]
        if "lastBuiltRevision" in action
    )


def check(what: str, held: object, detail: str = "") -> None:
    if not held:
        raise SystemExit(f"  FAILED   {what}\n{detail}")
    print(f"  ok       {what}", flush=True)


def prove() -> None:
    call, jenkins = plimsoll(), Jenkins()
    wait_for("Jenkins to start", lambda: jenkins.get("/job/through-plimsoll"), 5)

    # Nobody asks for these builds: Jenkins finds the branches by itself.
    for job, says in (("through-plimsoll", "at commit"), ("jmeter-alone", "Passed.")):
        good = jenkins.finished(job, "main", 1)
        log = jenkins.log(f"/job/{job}/job/main/1")
        check(f"{job}: main passes", good["result"] == "SUCCESS", log)
        check(f"{job}: and says what it did", says in log, log)
        bad = jenkins.finished(job, "failing", 1)
        log = jenkins.log(f"/job/{job}/job/failing/1")
        # The plan on this branch asks for pages that are not there. The branch the
        # test names does not, so this also shows whose plan was run.
        check(f"{job}: a broken change fails", bad["result"] == "FAILURE", log)

    test = find_test(call)
    runs = [call("GET", f"runs/{run['id']}") for run in runs_of(call, test)]
    tested = {run["configurationSnapshot"]["plans"][0]["commitSha"]: run for run in runs}
    built = {
        branch: commit_of(jenkins.get(f"/job/through-plimsoll/job/{branch}/1"))
        for branch in ("main", "failing")
    }
    check("Plimsoll ran the commits Jenkins built", set(built.values()) <= set(tested), str(tested))
    check(
        "and gave each its own verdict",
        [tested[built[branch]]["slaResult"] for branch in ("main", "failing")] == ["PASS", "FAIL"],
    )
    report = jenkins.get("/job/through-plimsoll/job/failing/1/testReport")
    check("the broken limit is in Jenkins' test report", report and report["failCount"] >= 1)

    artifacts = jenkins.get("/job/jmeter-alone/job/main/1")["artifacts"]
    names = {item["relativePath"] for item in artifacts}
    wanted = {"results/results.jtl", "results/jmeter.log", "results/report/index.html"}
    check("the results, log and report of JMeter are kept", wanted <= names, str(names))
    kept = jenkins.client.get(
        "/job/jmeter-alone/job/main/1/artifact/results/jmeter.log"
    ).raise_for_status()
    check("with the workload in the log", "threads=2" in kept.text, kept.text[:3000])
    check("and not the token", "API_TOKEN" not in kept.text, kept.text[:3000])

    # Long enough to be interrupted.
    call(
        "PATCH",
        f"tests/{test['id']}",
        version=call("GET", f"tests/{test['id']}")["version"],
        configuration={**test["configuration"], "durationSeconds": 300},
    )
    commit = push("A change")
    running = wait_for(
        "a pushed commit to be tested",
        lambda: next(
            (
                run
                for run in runs_of(call, test)
                if run["status"] == "RUNNING"
                and call("GET", f"runs/{run['id']}")["configurationSnapshot"]["plans"][0][
                    "commitSha"
                ]
                == commit
            ),
            None,
        ),
        5,
    )
    check("a push starts a build by itself", running)
    jenkins.post("/job/through-plimsoll/job/main/2/stop")
    stopped = jenkins.finished("through-plimsoll", "main", 2, minutes=2)
    check("the build can be cancelled", stopped["result"] == "ABORTED", str(stopped["result"]))
    wait_for(
        "the load to stop",
        lambda: call("GET", f"runs/{running['id']}")["status"] == "CANCELLED",
        1,
        lambda: jenkins.log("/job/through-plimsoll/job/main/2"),
    )
    check("and takes its load with it", True)


def runs_of(call: Callable[..., Any], test: Any) -> list[Any]:
    found: list[Any] = call("GET", f"projects/{test['projectId']}/runs")["items"]
    return found


if __name__ == "__main__":
    {"prepare": prepare, "prove": prove}[sys.argv[1]]()
