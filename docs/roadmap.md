# Roadmap

Scope per release. The organising rule: **v0.1 is a thin path that works
end to end**, not a broad set of half-features. Every architectural seam gets
built, with exactly one implementation behind each.

## v0.1 — Walking skeleton

One narrow path, complete and demonstrable.

### Definition of done

A user can:

- [x] Log in (single organisation, `ADMIN` and `VIEWER` only)
- [x] Create a project
- [x] Connect a Git repository and verify credentials
- [x] Verify the repository against its `plimsoll.yaml` manifest — or inferred
      defaults for a bare `.jmx` repo ([script repositories](architecture/07-script-repos.md))
- [x] Pin a `.jmx` plan to a resolved commit SHA
- [x] Define a performance test — virtual users, duration, linear ramp
- [x] Configure SLA rules
- [x] Validate the test and see every failure at once, not one at a time
- [x] Start a run across N generator containers
- [x] Watch live metrics stream over WebSocket
- [x] Stop a run cleanly, idempotently
- [x] See results with **correctly merged** percentiles
- [x] See grouped errors with counts and samples
- [x] See SLA pass/fail per rule
- [x] Download raw run artifacts

And an operator can:

- [x] Configure a target allowlist, without which no run starts
- [x] Create a generator pool for Docker
- [x] Run everything with `make dev` on a machine that has only Docker
- [x] Read a published version support policy — which versions get fixes and
      for how long, as [SECURITY.md](../SECURITY.md) commits to for the first
      release

Every item above is delivered **through the API**, demonstrated by the
integration suite and by the `curl` journey in the [README](../README.md).

The web interface covers the same journey: creating a project, a repository, and
a test, allowing targets, storing secrets, changing a test and its limits,
starting a run, and reading it.

A Kubernetes runtime and a Helm chart exist ahead of schedule. CI completes a run
through both on a throwaway cluster; neither has carried real traffic. The images
are published with [each release](releasing.md). See
[the chart's README](../infrastructure/kubernetes/README.md).

### Explicitly out of v0.1

Written down so nobody assumes otherwise: multi-tenancy, the full RBAC matrix,
scheduling, reports, baselines, notifications, CI/CD triggers, audit log UI,
requirements module, second executor, OIDC/SAML.

The database carries `organization_id` and row-level security from the first
migration — the *plumbing* for multi-tenancy is present, the product surface for
managing multiple organisations is not.

## v0.2 — Results a team can act on

Built, and in a release or on its way into the next:

- [x] `plimsoll test run --wait`, with exit codes and JUnit XML (0.1.1)
- [x] API keys with scopes and expiry; runs started once however often asked
- [x] Webhooks, single sign-on, the audit log, roles beyond two
- [x] A run stops itself when its target keeps failing (0.1.3)
- [x] Jenkins, results in InfluxDB and Grafana, any PostgreSQL, Azure and Google
      storage (0.1.3)
- [x] No measurement is lost with several workers, and a run says when one is missing
- [x] Baselines and comparison, tolerant of ordinary noise between runs
- [x] Reports: one file, HTML or PDF, for people without an account
- [x] Notifications: Slack, Teams and email
- [x] Limits on where a run can connect, made by the network
  ([ADR-0010](adr/0010-the-network-decides-where-a-run-connects.md))

### Next, in this order

Wrong results and ways round a control come first, then what a team needs every day.
Each line under a story is a test.

**1. Limits for a project** (product, SecOps)
*As a platform owner, I give each team its own targets and a ceiling, so that a mistake
in one test stays small.*

- A project's targets can only narrow the organisation's, now or after it changes
- A test above the project's users or duration does not start, and is told both figures
- One action stops every run of the organisation, and can be repeated safely

**2. Schedules** (product, developer)
*As a test lead, I have the same test run every night without me.*

- Once or repeating, with a time zone, and right on the days the clocks change
- With two workers, or one restarted at that moment, exactly one run starts
- One that cannot start says why, where the schedule is and to whoever is told of runs

**3. The small things of every day** (product, designer)
*As a tester, I copy last month's test and take the numbers into a spreadsheet.*

- A copied test is a test of its own, limits included, and says what it came from
- A CSV has the numbers the page has, and a name in it cannot become a formula

**4. Security events that can be seen** (SecOps, DevOps)
*As a security team, we notice an attack, and see who did what.*

- A failed sign-in, a throttled caller, a replayed session and a refused target each
  make one event, one count, and no secret in either
- What an API key did names the key
- A receiver that is away for an hour misses nothing

**5. Say when the generators were the limit** (performance)
*As a release owner, I do not blame the application for a generator that was
overloaded.*

- A generator starved of CPU makes the run inconclusive, exit 4, naming it and when
- A healthy run at the same load is not affected
- A generator whose clock is wrong is corrected or flagged

**6. The steady part of a run** (performance)
*As a performance engineer, I judge the load I asked for and not the climb to it.*

- Limits and baselines use what was measured after the ramp, and the page says so
- Both figures are shown

**7. Charts** (developer, performance)
*As an engineer, I see when it went wrong, not only that it did.*

- Response times, errors, throughput and active users over time, live and afterwards
- Reloading during a run keeps what was already drawn
- An eight-hour run opens in under three seconds

**8. Data that is not shared by accident** (developer)
*As a tester, every virtual user has its own account.*

- A file split over three generators gives each different rows, and all of them
- "Unique" refuses to start with fewer rows than users
- A setting that is not supported is refused, never ignored

**9. Load shapes** (developer, performance)
*As a tester, I ask for fifty requests a second, or steps, or a spike.*

- A target that stalls for ten seconds is still sent fifty a second, and the 99th
  percentile shows the stall

Then: a one-user check run that shows why an assertion failed; plan lint; run
verdicts on the pinned commit in GitHub; a guide to writing plans.

## v0.3 — Team platform

- **Project roles.** Somebody without a membership gets "not found" for
  another project's tests, runs and files. Monthly user-hours have a ceiling too
- **Sign-off.** Accepting a result needs a permission and a reason, cannot be edited
  afterwards, and is printed on the report
- **Reservations.** Two people asking for the last slot: one gets it
- **Approval before a run**, above a size that the project sets, by somebody else
- **Environments.** Test, staging and production of one project, each with its targets
- **Measured scale.** A benchmark anybody can repeat. 10,000 users for an hour with
  every measurement accounted for, before anybody writes "10,000"; the same again for
  50,000
- **Audit log and webhooks in the browser**
- Trend views: a metric across the last N runs of a test, not just one run
  against one baseline. Slow drift is invisible in a single diff and obvious in
  a line
- Global search and saved filters
- Tags across projects, tests, and runs

### Data governance

Enterprise pilots ask these questions during procurement, not after.

- **PII masking in artifacts.** Secret scrubbing already covers resolved
  variables, but a JTL captures request and response bodies — tokens, emails,
  customer records. Configurable masking at the agent, plus documentation
  stating plainly that raw artifacts inherit the sensitivity of the traffic
  they record
- **Organisation export and erasure** across PostgreSQL
  and object storage — a tested path, not a support ticket

### Adoption

- Migration guides: from commercial suites, from hand-rolled distributed
  JMeter, from hosted load-testing services
- `plimsoll import` — the helper [ADR-0002](adr/0002-git-sourced-scripts.md)
  promises for teams whose plans are not yet in Git

## v0.4 — Beyond one engine

- A second executor, k6 ([ADR-0009](adr/0009-k6-as-the-second-engine.md), proposed), specifically to flush JMeter-shaped
  assumptions out of the `Executor` interface
- External generators: BYO hosts outside any container runtime
- Monitor plugins: Prometheus and OpenTelemetry
- Correlating transactions with target-side traces

## v1.0 — Production hardening

The release where an enterprise can run Plimsoll as infrastructure rather than
as a pilot. Grouped by the question each item answers.

### Identity — "does it fit our access model?"

- SAML and LDAP (OIDC ships in v0.3)
- **SCIM provisioning.** Without automated deprovisioning, a leaver keeps
  access to a tool that generates production-scale load. This is the control
  auditors ask about
- **MFA (TOTP)** for local accounts, for deployments that run without SSO
- **Per-API-key network allowlists and default expiry.** A CI key that starts
  load tests should work from the CI network and nowhere else, and should
  expire unless deliberately renewed

### Availability — "what happens when it breaks?"

- High availability: multiple API and worker replicas, scheduler leader election
- Helm chart hardened for HA: replicas, disruption budgets, upgrade hooks
- **Backup and disaster recovery**, documented *and rehearsed*, covering
  PostgreSQL, object storage, and Redis AOF — with
  a stated RTO and RPO rather than an implied one
- **Zero-downtime upgrades.** Migrations already must be reversible; v1.0 adds
  the expand/contract convention so a schema change is safe against a running
  control plane, and states which version skips are supported
- Rate limiting per organisation, on top of the per-principal limits already
  present
- Full OpenTelemetry instrumentation, a documented Prometheus endpoint, a
  structured log schema keyed by `requestId`, and published control-plane SLOs

### Assurance — "can our security team sign this off?"

- **SBOM and signed releases as artifacts.** Done since 0.1.0: every image has a
  cosign signature and a signed CycloneDX SBOM, which
  [anyone can check](releasing.md#checking-an-image)
- **External penetration test**, scoped to what [SECURITY.md](../SECURITY.md)
  already declares in scope — tenancy isolation, target-policy bypass, the
  agent protocol, container escape
- **Air-gapped installation**: image mirroring instructions and a guarantee of
  no runtime internet dependency. The plugin rules in
  [script repositories](architecture/07-script-repos.md) exist to keep this
  achievable
- **Corporate proxy support**, documented and tested, for Git clone and the
  agent's outbound WebSocket
- Documented upgrade path and API stability guarantee

## Where it can be better, and where it is not

Better, for a team that wants to run it itself: no charge for each user or hour; data
that never leaves; every result tied to a commit, a load and a pool; a verdict that
tells a slow release from a broken test; targets refused unless allowed; ordinary
JMeter plans in your own Git, so leaving is easy.

Not better today: number of protocols, recording, load from many regions run by
somebody else, proven scale, and a support contract.

## Not planned

- **A recorder or a script editor.** JMeter has one.
- **Every protocol ever made**, desktop applications included.
- **Our own monitoring or dashboards.** We read from and send to those that exist.
- **A worldwide load network.** It costs money, invites abuse, and is the opposite of
  self-hosted.
- **A model that decides pass or fail.**

## Later

Automatic bottleneck detection · AI-assisted result analysis.

AI stays an assistant. Test execution and SLA evaluation must remain
deterministic and never depend on a model.

## What would change this plan

- If contributors arrive with deep JMeter expertise, executor work accelerates
  and v0.4 items move earlier.
- If early users need CI gating before regression detection, v0.2's CI items
  move into v0.1.
- If Redis Streams hits its limits sooner than expected, the RabbitMQ
  implementation behind `MessageBus` moves forward ([ADR-0005](adr/0005-redis-streams-over-rabbitmq.md)).
- If an enterprise pilot blocks on a specific v1.0 control — SCIM, an SBOM, a
  rehearsed restore — that item moves forward on its own. OIDC and the Helm
  chart already moved to v0.3 for exactly this reason. Procurement gates are
  not the same thing as production hardening, and mistaking one for the other
  is what leaves a good tool unadopted.

Dates are deliberately absent. This is a pre-alpha project without a delivery
team, and publishing dates it cannot hold would be worse than publishing none.
