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

## v0.2 — Regression detection

The release that makes the platform useful in a pipeline.

First, in this order, because each makes the ones after it worth more:

1. **Built, in 0.1.1:** [`plimsoll test run --wait`](cli.md), with
   separate exit codes for "too slow", "could not run" and "inconclusive", and
   JUnit XML. A pipeline must not confuse a slow release with a broken test.
2. **Built, not yet released:** stop a run by itself when the target's error
   rate stays high, and fail it
   ([execution plane](architecture/02-execution-plane.md#stopping-a-failing-target)).
3. An inconclusive verdict when the generators, not the target, were the limit.
4. A warning when a CSV file is copied to several generators, which then all use
   the same users.
5. Baselines and comparison, tolerant of ordinary noise between runs.

The full list:

- Baselines: mark a completed run as a baseline
- Run comparison with regression highlighting
- Per-transaction drill-down, backed by raw artifacts rather than a transaction table
- API keys with scopes
- CI-triggered runs with `Idempotency-Key`
- Webhooks: `run.started`, `run.completed`, `run.failed`, `sla.failed` —
  managed via the subscription API, with rotatable HMAC secrets
- GitHub App credential for script repositories; run verdicts posted back to
  the pinned commit as check runs
- Data distribution modes for CSV files — shared, partitioned, unique-per-VU
  ([execution plane](architecture/02-execution-plane.md))
- Plan static analysis in `verify`: risky JMX elements flagged, with a
  per-organisation element policy ([security](architecture/05-security.md))
- `plimsoll` CLI: `test run --wait` and `run wait` are built; `login` and
  `run status` are not
- `plimsoll plan lint` — plan hygiene checks, runnable as a pre-commit hook or
  CI step in the script repository and packaged as a GitHub Action
  ([script repositories](architecture/07-script-repos.md))
- Tester-facing guide: writing JMeter plans for Plimsoll
- Full audit log

Degraded runs cannot become baselines, and are flagged in every comparison.

## v0.3 — Team platform

- Full RBAC matrix, organisation and project roles
- Multi-tenancy product surface
- OIDC single sign-on — moved ahead of v1.0, because SSO gates enterprise
  pilots rather than production hardening
- Kubernetes deployment via Helm chart — the production runtime gets a
  first-class install path
- Audit-log streaming: webhook, syslog, or S3 export into the SIEMs
  enterprises already run
- Capacity-planning guide with measured generator sizing tables
- Scheduling: one-time, daily, weekly, cron
- Reports: executive summary, performance summary, SLA, comparison — HTML, PDF, CSV, JSON
- Trend views: a metric across the last N runs of a test, not just one run
  against one baseline. Slow drift is invisible in a single diff and obvious in
  a line
- Notifications: email, Slack, Microsoft Teams, webhook
- Global search and saved filters
- Tags across projects, tests, and runs

### Data governance

Enterprise pilots ask these questions during procurement, not after.

- **Per-project target allowlists**, layered under the organisation policy and
  never widening it. Ships with project roles because it is the same idea:
  a team should reach only what its project is authorised to reach
  ([ADR-0007](adr/0007-target-policy-rejects-by-default.md))
- **PII masking in artifacts.** Secret scrubbing already covers resolved
  variables, but a JTL captures request and response bodies — tokens, emails,
  customer records. Configurable masking at the agent, plus documentation
  stating plainly that raw artifacts inherit the sensitivity of the traffic
  they record
- **Organisation export and erasure** across PostgreSQL, Timescale hypertables,
  and object storage — a tested path, not a support ticket

### Adoption

- Migration guides: from LoadRunner concepts, from hand-rolled distributed
  JMeter, from hosted load-testing services
- `plimsoll import` — the helper [ADR-0002](adr/0002-git-sourced-scripts.md)
  promises for teams whose plans are not yet in Git

## v0.4 — Beyond one engine

- A second executor — k6 or Locust — specifically to flush JMeter-shaped
  assumptions out of the `Executor` interface
- Step and spike ramp profiles via `jpgc-casutg`
- Throughput and arrival-rate workload models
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
  PostgreSQL with Timescale hypertables, object storage, and Redis AOF — with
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
