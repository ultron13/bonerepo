# Plimsoll documentation

## Architecture

Read in order the first time.

| | |
| --- | --- |
| [1. Overview](architecture/01-overview.md) | What the system is, the two planes, components, principles |
| [2. Execution plane](architecture/02-execution-plane.md) | Runtimes, agent, workload model, run lifecycle, failure handling |
| [3. Metrics pipeline](architecture/03-metrics-pipeline.md) | JTL → histogram → merge → dashboard, and why percentiles are hard |
| [4. Data model](architecture/04-data-model.md) | Schema, tenancy, retention, migrations |
| [5. Security](architecture/05-security.md) | Threat model, target policy, auth, secrets, isolation |
| [6. API](architecture/06-api.md) | REST and WebSocket surface, idempotency, CI integration |
| [7. Script repositories](architecture/07-script-repos.md) | The tester-owned repo contract: layout, `plimsoll.yaml`, plugins, verify |
| [8. Access to a project](architecture/08-project-access.md) | A design: who may see a project, and what they may do there |
| [9. Roles from groups](architecture/09-roles-from-groups.md) | A design: roles from the groups of single sign-on |

## Using it

- [Installing](install.md): your own copy, on one server or on Kubernetes
- [Writing a plan](writing-plans.md): from one request to people who sign in and buy
- [Load tests in a pipeline](cli.md): Jenkins, GitHub Actions, GitLab
- [Results in Grafana and other tools](results-elsewhere.md)
- [Where files are kept](storage.md): Amazon, Azure, Google, or your own
- [Operations](operations.md)

## Decision records

Why things are the way they are. Disagreeing with one is a legitimate way to
open a discussion.

| | |
| --- | --- |
| [ADR-0001](adr/0001-modular-monolith.md) | Modular monolith, not microservices |
| [ADR-0002](adr/0002-git-sourced-scripts.md) | Test plans come from Git, not uploads |
| [ADR-0003](adr/0003-kubernetes-native-generators.md) | Ephemeral containers with a pluggable runtime |
| [ADR-0004](adr/0004-hdr-histogram-metric-merging.md) | Merge histograms; never average percentiles |
| [ADR-0005](adr/0005-redis-streams-over-rabbitmq.md) | Redis Streams for v0.1, behind an interface |
| [ADR-0006](adr/0006-jmeter-first-executor.md) | Orchestrate JMeter; build no engine |
| [ADR-0007](adr/0007-target-policy-rejects-by-default.md) | The target policy rejects; it never merely warns |
| [ADR-0008](adr/0008-any-postgresql-will-do.md) | Any PostgreSQL will do: no extension, no role that ignores policies |
| [ADR-0009](adr/0009-k6-as-the-second-engine.md) | Proposed: k6 as the second engine, kept apart |
| [ADR-0010](adr/0010-the-network-decides-where-a-run-connects.md) | The network decides where a run connects |
| [ADR-0011](adr/0011-when-the-generator-was-the-limit.md) | A run whose generators were short of processor proves nothing |
| [ADR-0012](adr/0012-load-as-a-rate.md) | New users at a rate, by JMeter's Open Model Thread Group |
| [ADR-0013](adr/0013-results-as-commit-statuses.md) | Results in GitHub are commit statuses, with a token |
| [ADR-0014](adr/0014-project-roles.md) | Who may see a project, and what they may do there |
| [ADR-0015](adr/0015-roles-from-groups.md) | Roles from the groups of single sign-on |
| [ADR-0016](adr/0016-less-load-than-was-asked.md) | A run with less load than was asked proves nothing |

## Planning

- [Scope](scope.md) — what an enterprise platform needs, and where we are
- [Roadmap](roadmap.md) — what comes next, in order
- [How the team works](team.md) and [what we build on](tools.md)
- [Design record](superpowers/specs/) — the design conversation this structure came from

## Contributing

[CONTRIBUTING.md](../CONTRIBUTING.md) · [SECURITY.md](../SECURITY.md) ·
[GOVERNANCE.md](../GOVERNANCE.md) · [SUPPORT.md](../SUPPORT.md) ·
[CODE_OF_CONDUCT.md](../CODE_OF_CONDUCT.md)

## Conventions in these documents

- Diagrams are Mermaid, so they render on GitHub and stay diffable.
- SQL is illustrative of intent. Alembic migrations are the source of truth once
  they exist.
- Where a decision has a real cost, the cost is stated. A document that only
  lists advantages is marketing, not design.
