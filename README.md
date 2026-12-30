<h1 align="center">Plimsoll</h1>

<p align="center">
  <strong>Open-source performance-testing control plane.</strong><br>
  Orchestrate JMeter across many load generators, measure it correctly,<br>
  and gate your pipeline on the result.
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: Apache 2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue.svg"></a>
  <img alt="Status: pre-alpha" src="https://img.shields.io/badge/status-pre--alpha-orange.svg">
</p>

---

> A ship's **Plimsoll line** is the mark on the hull showing the maximum load it
> can safely carry. That is what a performance SLA is, and it is what this
> project measures.

> [!WARNING]
> **Pre-alpha.** The v0.1 path works end to end: a test in Git runs across
> generator containers and comes back with merged percentiles and a verdict. It
> has not been run in production, and nobody outside the project has reviewed
> its security. [Releases](https://github.com/ultron13/bonerepo/releases) are
> pre-releases. See [the roadmap](docs/roadmap.md) for what is missing.

## What it is

Load-generation engines are a solved problem — JMeter, k6, Gatling, and Locust
are all excellent. The layer *above* them gets less attention: the shared
control plane that teams run a performance practice on.

Plimsoll is that layer. It keeps your test assets in Git, provisions load
generators as containers, streams results back in real time, evaluates them
against SLAs and against the last run you were happy with, and reports pass or
fail to your pipeline.

**Plimsoll does not implement a virtual-user engine.** It drives Apache JMeter,
and the executor interface is designed so other engines can be added without
touching the control plane.

## Why it exists

| Problem | What Plimsoll does |
| --- | --- |
| Test plans drift from the code they test | Plans live in Git; every run pins a commit SHA |
| Distributed JMeter reports wrong percentiles | Merges HDR histograms instead of averaging per-node percentiles |
| Load generators are pets that must be provisioned and babysat | Generators are ephemeral containers or Kubernetes pods, created per run |
| Performance testing sits outside CI | An API-triggered run returns a pass/fail your pipeline can block on |

### The percentile problem, specifically

One load generator reports a p95 of 200 ms and another 2,000 ms. The combined
p95 is somewhere between the two, and nothing in those numbers says where: it
depends on how the samples behind them are spread. Averaging gives 1,100 ms,
which is a guess. Tools that average per-node percentiles misreport the exact
number most teams put in their SLA, and do it worst when one generator sees
something the others do not.

Plimsoll has each agent fold raw samples into an
[HDR histogram](http://hdrhistogram.org/), ships the mergeable sketch rather
than a summary, and computes percentiles once from the merged histogram. The
answer is correct by construction.

## Architecture

```mermaid
flowchart TB
    USER["People"] --> WEB["web · Next.js"]
    CI["Pipelines"] --> API

    subgraph CP["Control plane"]
        WEB -.- API["api · FastAPI"]
        API --> PG[("PostgreSQL")]
        API <--> REDIS[("Redis")]
        REDIS <--> WORKER["worker<br/>runs · schedules · metrics<br/>exports · notifications · verdicts"]
        WORKER --> PG
    end

    WORKER -->|"fetches once,<br/>at one commit"| GIT[("Git repo<br/>.jmx + CSV data")]
    WORKER -->|bundle| S3[("S3, Azure Blob or<br/>Google Cloud Storage")]
    WORKER -->|"Docker or Kubernetes"| GEN

    subgraph EP["Execution plane · made for one run, gone after it"]
        GEN["generator<br/>JMeter + plimsoll-agent"]
    end

    GEN -->|"HDR sketches"| API
    GEN <-->|"plan, raw results"| S3
    GEN ==>|"only where permitted"| TARGET["System under test"]
    WORKER --> OUT["Slack · Teams · email<br/>webhooks · InfluxDB · GitHub"]
```

The control plane and execution plane are strictly separated: the API never runs
virtual users, and a long test can never block it.

## Install it

On a server of your own, with its own passwords, database and https:

```bash
git clone --branch v0.1.11 https://github.com/ultron13/bonerepo.git plimsoll && cd plimsoll
./infrastructure/single-server/server.sh install --host plimsoll.example.com --admin you@example.com
```

It needs Docker. [Installing](docs/install.md) has the rest: certificates, backups, upgrades,
and Kubernetes. To look around on your own machine first, go on here.

## Quickstart

```bash
git clone https://github.com/ultron13/bonerepo.git
cd bonerepo
make dev
```

One command, no Kubernetes required: six control-plane containers plus a small
bundled demo target. `make dev` seeds a demo project with a JMeter plan — and a
target-policy allowlist entry for the bundled target, since an empty allowlist
permits no runs — so there is something to run, and something it is allowed to
hit, immediately. It also starts a small Git server holding the demo plan, so
nothing on this path depends on reaching the internet.

### Watch it in a browser

<http://localhost:3000>, signed in with the seeded administrator, lists the runs
and opens one: its status, the commit and bundle it is pinned to, windows
arriving live while it runs, the merged percentiles, the SLA verdict per rule,
and the failures grouped by what they are.

Projects, repositories, and tests can be created there too, along with the
allowed targets and stored secrets a test needs. The same journey over the API
is below.

### Take the demo from Git to a finished run

Sign in as the seeded administrator:

```bash
TOKEN=$(curl -sX POST http://localhost:8000/api/v1/auth/login \
  -H 'content-type: application/json' \
  -d '{"email":"admin@demo.plimsoll.dev","password":"plimsoll-demo-password"}' \
  | jq -r .accessToken)
AUTH="authorization: Bearer $TOKEN"
```

Find the seeded script repository and verify it. `verify` resolves the ref,
reads the plan and its `plimsoll.yaml`, and reports every finding at once:

```bash
PROJECT=$(curl -s -H "$AUTH" 'http://localhost:8000/api/v1/projects?limit=200' \
  | jq -r '.items[] | select(.projectKey=="DEMO") | .id')
REPO=$(curl -s -H "$AUTH" "http://localhost:8000/api/v1/projects/$PROJECT/script-repos" \
  | jq -r '.items[0].id')

curl -sX POST -H "$AUTH" "http://localhost:8000/api/v1/script-repos/$REPO/verify" | jq
```

Pin the branch to the commit it currently names. Repeating this returns the same
version rather than a second one — a commit SHA is immutable, so pinning it
twice describes the same thing:

```bash
curl -sX POST -H "$AUTH" -H 'content-type: application/json' \
  -d '{"ref":"main"}' \
  "http://localhost:8000/api/v1/script-repos/$REPO/versions" | jq '{commitSha, checksum}'
```

Ask whether the seeded test will actually run:

```bash
TEST=$(curl -s -H "$AUTH" "http://localhost:8000/api/v1/projects/$PROJECT/tests" \
  | jq -r '.items[] | select(.name=="Demo checkout test") | .id')

curl -sX POST -H "$AUTH" "http://localhost:8000/api/v1/tests/$TEST/validate" | jq
```

The answer is a list of checks, not a single yes or no, and every one of them
runs: the plans add up to the workload, each ref resolves, each plan parses,
every variable it references has a stored value, every target host it reaches is
inside the allowlist, the plan takes its virtual users from the workload, and
the pool has the capacity. To watch it refuse, point
the plan's `API_HOST` variable somewhere the allowlist does not permit and
validate again — `TARGET_ALLOWED` fails and names the host.

### Start it, watch it, stop it

Starting a run pins everything it needs first. The response carries a
`configurationSnapshot` holding the resolved commit SHAs, the workload, and the
allocation — a branch that moves mid-run cannot change what executed:

```bash
RUN=$(curl -sX POST -H "$AUTH" -H "idempotency-key: build-1234" \
  "http://localhost:8000/api/v1/tests/$TEST/runs" | jq -r .id)

curl -s -H "$AUTH" "http://localhost:8000/api/v1/runs/$RUN" \
  | jq '{status, snapshot: .configurationSnapshot.plans[0].commitSha}'
```

The `Idempotency-Key` is what a pipeline sends so that a retried step does not
start a second load test. In a pipeline, use [the `plimsoll` command](docs/cli.md)
rather than `curl`: it starts the run, waits, and exits with the result.

If preflight fails, no run is created: the answer is `422 TEST_NOT_RUNNABLE`
carrying every failing check, the same list `validate` returns.

Poll the status endpoint to watch it move `QUEUED → ALLOCATING → STARTING →
RUNNING`. Each generator is a real container, and `docker ps` shows them appear:

```bash
watch -n2 "curl -s -H '$AUTH' \
  http://localhost:8000/api/v1/runs/$RUN/status | jq '{status, degraded, generators}'"
```

The seeded test runs for five minutes. Stop it early and the load winds down
while what it measured still counts; `cancel` instead abandons the run. Both are
idempotent — repeat either as often as you like and the answer stays `200`:

```bash
curl -sX POST -H "$AUTH" "http://localhost:8000/api/v1/runs/$RUN/stop" | jq .status
```

When the run ends its containers are removed. A generator that dies mid-run is
never restarted and never quietly ignored: the run is failed, or marked
`degraded`, because a result produced with less load than planned must not pass
as a full one.

### Read what it measured

Percentiles are computed once, from HDR sketches merged across every generator
— never averaged, which is the mistake this project exists to avoid:

```bash
curl -s -H "$AUTH" "http://localhost:8000/api/v1/runs/$RUN/metrics" | jq '.transactions[]'
curl -s -H "$AUTH" "http://localhost:8000/api/v1/runs/$RUN/errors" | jq '{total, items}'
```

Failures are grouped by what they are rather than repeated: the message has its
identifiers and numbers normalised away, so one fault seen a thousand times is
one row with a count and one verbatim example.

If the test carried SLA rules, the finished run also has a verdict — `slaResult`
for the run, and `summary.sla.rules` for each rule with the value it actually
measured. A rule whose transaction produced no data reports `SKIPPED` and fails
the run: a gate that cannot see does not open.

To watch it happen instead of reading it afterwards, subscribe while the run is
in flight — the socket carries each merged window as it closes:

```bash
# websocat, or any WebSocket client. The token is the first message rather than
# part of the address, because addresses end up in logs.
(echo "{\"type\":\"auth\",\"token\":\"$TOKEN\"}"; cat) \
  | websocat "ws://localhost:8000/ws/runs/$RUN"
```

### Take the results away

A finished run leaves the raw JMeter results and the engine's log in object
storage. The list names them; the download answers `302` to a short-lived
signed URL rather than streaming a large file through the control plane:

```bash
curl -s -H "$AUTH" "http://localhost:8000/api/v1/runs/$RUN/artifacts" \
  | jq '.items[] | {name, size}'

curl -sL -H "$AUTH" \
  "http://localhost:8000/api/v1/runs/$RUN/artifacts/results.jtl" -o results.jtl
head -2 results.jtl
```

That JTL is ordinary JMeter output — every sample, with its timestamp, elapsed
time, label, and result — so it opens in any tool that already reads one.
With several generators, add `?generator=1` to choose whose.

Locally, generators are Docker containers. In production the same image runs as
Kubernetes pods. Only the launcher differs — see
[ADR-0003](docs/adr/0003-kubernetes-native-generators.md). To check that a pool
can actually launch one:

```bash
POOL=$(curl -s -H "$AUTH" 'http://localhost:8000/api/v1/generator-pools?limit=200' \
  | jq -r '.items[] | select(.name=="local-docker") | .id')

curl -sX POST -H "$AUTH" \
  "http://localhost:8000/api/v1/generator-pools/$POOL/test-connection" | jq
```

## Documentation

| | |
| --- | --- |
| [Architecture overview](docs/architecture/01-overview.md) | Start here |
| [Execution plane](docs/architecture/02-execution-plane.md) | Runtimes, agent, run lifecycle |
| [Metrics pipeline](docs/architecture/03-metrics-pipeline.md) | JTL → histogram → merge → UI |
| [Data model](docs/architecture/04-data-model.md) | Schema and tenancy |
| [Security](docs/architecture/05-security.md) | Auth, secrets, target policy |
| [API](docs/architecture/06-api.md) | REST and WebSocket surface |
| [Script repositories](docs/architecture/07-script-repos.md) | The contract for the repo holding your `.jmx` plans |
| [Decision records](docs/adr/) | Why things are the way they are |
| [Writing a plan](docs/writing-plans.md) | From one request to people who sign in and buy, with plans to copy |
| [Pipelines](docs/cli.md) | The `plimsoll` command and its exit codes |
| [Scope](docs/scope.md) | What an enterprise platform needs, and where this is |
| [Roadmap](docs/roadmap.md) | Scope per release |
| [Tools](docs/tools.md) | What it is built on, and what was not chosen |
| [How the team works](docs/team.md) | Roles, steps, and what done means |

## Contributing

Contributions are welcome, and the pre-alpha stage is the best time to influence
the design. Start with [CONTRIBUTING.md](CONTRIBUTING.md); argue with the
[ADRs](docs/adr/) if you disagree with them — that is what they are for.

Please report security issues privately per [SECURITY.md](SECURITY.md) rather
than in a public issue.

## Responsible use

Plimsoll generates real traffic against real systems. Directing it at
infrastructure you are not authorised to test is an attack, and in most
jurisdictions a crime. Plimsoll enforces an explicit target policy and records
who started every run — see [SECURITY.md](SECURITY.md). Do not remove those
controls to test something you do not own.

## License

[Apache License 2.0](LICENSE).

Plimsoll is an independent open-source project. It is not affiliated with,
endorsed by, or derived from OpenText, Micro Focus, or the LoadRunner product
family. Apache JMeter is a trademark of the Apache Software Foundation.
