# The tools we build on

Plimsoll adds the control plane: planning, running, merging, judging, access and
evidence. Everything else should be somebody's well-kept open-source project.
Reviewed 2026-12-25. "Checked" means the version or licence was read in the project's
own pages that day; the rest is from general knowledge and is checked when adopted.

**The rule:** nothing we ship may carry a licence that reaches into a user's own
code, download anything while a test is running, or be a service that everybody has
to operate for the sake of a few.

## In the product

| Need | Choice | Licence | State |
| --- | --- | --- | --- |
| Load engine | **Apache JMeter** 5.6.3 | Apache-2.0, checked | In use |
| Second engine | **k6**, unmodified, as its own process in an image people choose | AGPL-3.0 | Proposed, [ADR-0009](adr/0009-k6-as-the-second-engine.md) |
| Python tests | **Locust** | MIT, checked | After k6 |
| Browser timing | **Playwright**, a few browsers beside the load | Apache-2.0 | Later |
| Latency distributions | **HdrHistogram** | Public domain / BSD | In use |
| Load shapes | JMeter's own Open Model group, for a rate, steps and spikes | Apache-2.0 | In use, [ADR-0012](adr/0012-load-as-a-rate.md). Not the Custom Thread Groups plugin |
| Slow drift over many runs | **Apache Otava** | Apache-2.0, checked; still incubating | For trends, behind our own interface |
| Reports | **WeasyPrint**, one page as HTML and as PDF | BSD, checked | In use: `GET /runs/{id}/report` |
| Slack, Teams, email | **Apprise**, limited to those three | BSD-2, checked | [In use](operations.md#telling-people) |
| Schedules | PostgreSQL and the worker we have | — | Next. Not Airflow or Temporal: one more service each |
| Stand-ins for other people's systems | **WireMock**, one per run | Apache-2.0, checked | Later |

## Around the product

| Need | Choice | Notes |
| --- | --- | --- |
| Dashboards | **Grafana**, **InfluxDB** | [Built](results-elsewhere.md) |
| Watching Plimsoll itself | **Prometheus**, through its operator | [Built](operations.md#being-told): metrics, twelve alerts and a Grafana dashboard |
| Traces and logs | **OpenTelemetry** Collector, to any store | One setting, off by default |
| PostgreSQL on Kubernetes | **CloudNativePG**, or the cloud's own | Example only |
| Secrets on Kubernetes | **External Secrets** | The chart already takes an existing secret |
| More workers under load | **KEDA**, on the length of the stream | Safe since a run has one writer at a time |
| Recording a journey | JMeter's recorder, or **mitmproxy**, on the tester's machine | We write the guide, not a recorder |

The chart works with these and installs none of them.

## Keeping it safe

| Need | Choice | State |
| --- | --- | --- |
| Images and SBOMs | **Trivy**, **cosign** | In use. Actions pinned by hash |
| Workflows | **zizmor** | In use, on every change. `make workflows-test` |
| Code | **CodeQL** (free here, not open source) | In use, on every change and weekly |
| Secrets in commits | **Gitleaks** | In use, over all of history. `make secrets-test`. Its successor is worth watching |
| Updates | **Dependabot** | In use: weekly, a week behind, security fixes at once |
| How it was built | **SLSA** provenance | Next |
| The API, attacked | **Schemathesis** nightly, **ZAP** optional | Local stack only |
| On the cluster | **Falco**, **Kyverno** | The operator's choice; examples only |
| Security events | Collector to **Loki** or **OpenSearch**; **Wazuh** for a full SIEM | Examples only |

One scanner for one job. Two that disagree teach people to ignore both.

## Looked at, and not chosen

- **Taurus**: does what our worker does, and fetches engines while running.
- **Artillery, oha, wrk2**: add little over k6, or report percentiles that cannot be
  merged.
- **Gatling**: its results file is undocumented, and parts of it carry another licence.
- **Velero** as the backup: what matters is in PostgreSQL and the bucket.
- **Our own recorder, monitoring or dashboards.** Good ones exist.
- **A charting library for the run page.** Four small line charts are one file of
  our own, and nothing to keep up to date. A chart that needs more is Grafana's.
