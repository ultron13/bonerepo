# 1. Architecture overview

**Read this first.** Everything else in `docs/architecture/` assumes it.

## What Plimsoll is

A centralised control plane for performance testing. Teams register Git
repositories containing JMeter test plans, define performance tests against
them, run those tests across ephemeral containerised load generators, watch
results stream in live, evaluate them against SLAs, compare them to baselines,
and trigger the whole thing from CI.

## What Plimsoll is not

Plimsoll does **not** implement a virtual-user engine. Apache JMeter does that,
and does it better than a new project would. Plimsoll orchestrates, measures,
stores, analyses, and reports.

This is the central strategic decision. The open-source ecosystem has excellent
load-generation engines and no good shared control plane. Building another
engine would compete where the field is strongest and leave the actual gap
unfilled. See [ADR-0006](../adr/0006-jmeter-first-executor.md).

## The two planes

```mermaid
flowchart LR
    subgraph CONTROL["Control plane: always available"]
        direction TB
        C1["Tests, schedules, baselines"]
        C2["Who may do what, and how much"]
        C3["Starting, watching and ending runs"]
        C4["Results, verdicts, reports, notifications"]
    end

    subgraph EXEC["Execution plane: made for one run, untrusted"]
        direction TB
        E1["Virtual users"]
        E2["Request generation"]
        E3["Local measurement"]
        E4["Artifact upload"]
    end

    CONTROL -->|"the plan at one commit, commands"| EXEC
    EXEC -->|"histogram sketches, heartbeats, artifacts"| CONTROL
```

Separating these is the most important structural decision in the system.
It means a thirty-minute test at 5,000 virtual users cannot slow down, block, or
crash the API that people are using to look at last week's results.

The control plane treats the execution plane as **untrusted and unreliable**.
Generators disappear, restart, duplicate messages, and report late. Heartbeats,
idempotency, timeouts, and state reconciliation are therefore mandatory rather
than defensive extras.

## Component map

```mermaid
flowchart TB
    PEOPLE["People"] --> WEB["web · Next.js"]
    PEOPLE -->|"REST, live socket"| API
    CI["Pipelines<br/>plimsoll CLI"] --> API["api · FastAPI"]
    IDP["Identity provider<br/>OpenID Connect"] <--> API
    API -->|"reads and checks a plan"| GIT[("Git<br/>test plans")]

    API --> PG[("PostgreSQL<br/>everything that must last")]
    API <--> REDIS[("Redis<br/>streams, announcements, locks")]
    API --> STORE[("Object storage<br/>S3, Azure or Google")]
    REDIS <--> WORKER["worker"]
    WORKER --> PG
    WORKER --> STORE
    WORKER -->|"fetches it once"| GIT

    WORKER --> RUNTIME{{"GeneratorRuntime"}}
    RUNTIME -->|"Docker or Kubernetes"| GEN["generators<br/>JMeter + plimsoll-agent"]
    GEN -->|"one outbound socket"| API
    GEN <-->|"plan in, raw results out<br/>signed links"| STORE
    GEN ==>|"load, only where permitted"| SUT["System under test"]

    WORKER --> TELL["Slack · Teams · email · webhooks<br/>GitHub, on the commit"]
    WORKER --> INFLUX["InfluxDB, for Grafana"]
    PROM["Prometheus"] -.->|"/metrics"| API
    PROM -.-> WORKER
```

A person's browser loads the pages from `web` and talks to `api` directly. A generator
talks to `api` and to object storage, and to neither Redis nor PostgreSQL: it runs a
stranger's plan, and holds no credential for either.

### What the worker does

One process, with loops that do not wait for each other. A chat service that is down
delays messages, and no run.

```mermaid
flowchart LR
    PG[("PostgreSQL")]
    REDIS[("Redis")]

    subgraph W["worker, one or more"]
        direction TB
        SCH["schedules<br/>start what is due"]
        REC["reconciler<br/>moves each run on, and judges it"]
        MET["metrics<br/>merges sketches"]
        EXP["exports"]
        NOT["notifications"]
        HOOK["webhooks"]
        PRO["probes<br/>is this pool usable?"]
        MNT["maintenance<br/>retention, clean-up"]
    end

    PG -->|"due"| SCH -->|"runs.execution"| REDIS
    REDIS -->|"runs.execution"| REC
    REDIS -->|"metrics.ingestion"| MET --> PG
    PG -->|"waiting events"| HOOK --> OUT3["Any signed receiver"]
    REDIS -->|"pools.probe"| PRO
    REC --> GEN["generators"]
    PG -->|"stored windows"| EXP --> OUT1["InfluxDB"]
    PG -->|"ended runs"| NOT --> OUT2["Slack · Teams · email"]
    MNT --> PG
```

What is due, sent and told is kept in PostgreSQL and not in a queue, so a worker that
dies loses none of it. With several workers, one has a run at a time: a lease in Redis,
which another takes over when it lapses. [How runs survive that](02-execution-plane.md#failure-handling).

A **modular monolith plus separately deployable workers** — not microservices.
One API application, one worker application, one agent. Modules have real
internal boundaries (`api → service → repository → model`) so components can be
extracted later without redesigning the domain.

## Functional modules

Authentication · users · organisations · projects · script repositories · script
versions · performance tests · workload modelling · generator pools · scheduling
· execution · runtime monitoring · metrics collection · transaction analytics ·
results · baselines · SLA engine · reports · dashboard · notifications · audit
log · REST API · CI/CD integration · administration.

Not all ship at once. See [the roadmap](../roadmap.md) for what lands when.

## Technology

| Layer | Choice | Note |
| --- | --- | --- |
| Frontend | React, TypeScript, Next.js, Tailwind | |
| Server state | TanStack Query | Not Redux |
| Backend | Python 3.12+, FastAPI, SQLAlchemy 2.0, Pydantic v2 | |
| Migrations | Alembic | Never hand-edit production schema |
| Database | PostgreSQL 15 or later | |
| Time series | An ordinary table in the same database | Any managed PostgreSQL will do — [ADR-0008](../adr/0008-any-postgresql-will-do.md) |
| Queue & cache | Redis Streams | Valkey locally. Behind a `MessageBus` interface |
| Object storage | S3 or anything like it, Azure Blob, or Google Cloud Storage; SeaweedFS locally | Artifacts and reports only. [Choosing one](../storage.md) |
| Load engine | Apache JMeter | Apache-2.0, no licence friction |
| Agent | Python | Ships in the generator image |
| Runtimes | Docker locally, Kubernetes in production | Identical image |
| Reports | Jinja2, WeasyPrint | HTML, and the same page as PDF |
| Notifications | Apprise | Slack, Teams and email, and nothing else it can do |
| Schedules | cronsim | Right on the days the clocks change |
| Observability | Prometheus metrics, alerts, a Grafana dashboard | [Operations](../operations.md) |
| Tests | pytest, Playwright | |

## Local footprint

`make dev` starts **six** control-plane containers — `postgres`, `redis`,
`objectstore`, `api`, `worker`, `web` — plus `demo-target`, a small bundled web
application the seeded demo project is authorised to load test. The target
policy has no permit-all state ([security](05-security.md)), so the demo ships
its own system under test with a seeded allowlist entry; without it, a new
user's first run would fail on policy. `demo-target` is demo workload, not a
control-plane service, and sits outside the six-container budget of
[ADR-0005](../adr/0005-redis-streams-over-rabbitmq.md). So do three stand-ins for what a
deployment already has: `script-fixture` for Git, `idp-fixture` for sign-in, and `mail`,
which keeps every message and sends none. Generator containers
are created on demand and removed after each run.

There is no monitoring stack in it. Contributor onboarding is treated as a first-class
constraint: a heavyweight default costs more contributors than the missing dashboards
are worth. `make alerts-test` and `make grafana-test` bring their own.

## Governing principles

1. **Never run virtual users in the API process.** Enqueue, orchestrate,
   execute — three separate places.
2. **Never use PostgreSQL as a high-volume metric event bus.** Aggregate at the
   agent, ship sketches, write aggregates.
3. **Every run gets an immutable configuration snapshot**, including resolved
   commit SHAs. Historical results must be reproducible.
4. **Separate the control plane from the execution plane.**
5. **Build the executor abstraction before the second executor**, but validate
   it with a real one first.
6. **Metrics share one schema** regardless of engine, so the UI never learns
   what JMeter is.
7. **Never couple screens to database models.** `Database → repository →
   service → DTO → frontend`.
8. **Asynchronous jobs** for reports, imports, execution, aggregation, and
   notifications.
9. **API-first.** Anything the UI can do, the API can do.
10. **Treat generators as untrusted remote workers.**

## Definition of architectural success

> A user can define a performance test against a JMeter plan in a Git
> repository, model a workload, run it across distributed containerised
> generators, watch it in real time, get correctly-merged percentiles, evaluate
> SLAs, compare against a baseline, generate a report, and trigger the identical
> process from CI.

Everything else — more protocols, more integrations, AI analysis — comes after.
