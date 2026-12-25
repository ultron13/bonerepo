# Changelog

What changes for somebody who runs or uses Plimsoll. Each
[release](https://github.com/ultron13/bonerepo/releases) has the full notes and how to
upgrade. Versions follow [semantic versioning](https://semver.org); before 1.0, a minor
version may change an interface.

## Unreleased

### Fixed
- A deleted test could still be started.
- **Results could be lost with two workers**, which is the chart's default, and nothing
  said so. Until you upgrade, run one: `--set worker.replicas=1`.
- Throughput of short runs read too low, and of rare transactions too high.
- InfluxDB could be sent one request more than there was.

### Added
- Each run can connect only to what its organisation permits, enforced by the network.
- Baselines: compare every run with one you were happy with, and fail a worse one.
- Reports as PDF or HTML. Notifications to Slack, Teams and email.
- Copy a test. Results as CSV, for a spreadsheet.
- Schedules: a test runs by itself, once or again and again, in your time zone.
- Limits for a project and for the organisation: targets, users at once, longest test. One
  button stops every run.
- Prometheus alerts and a Grafana dashboard for Plimsoll itself.

### Upgrading
- Upgrade the chart together with the images: the worker needs a new permission.
- A redirect to a host that only `.example.com` covers is refused. Permit it by name.
- Migrations 0017 to 0022.

## 0.1.3 (2026-12-25)
- Any PostgreSQL from 15 on; storage on Azure and Google; results to InfluxDB; Jenkins
  examples; a run stops itself when its target keeps failing; secrets kept out of logs.

## 0.1.2 (2026-12-24)
- A page for API keys, and a warning before one expires.

## 0.1.1 (2026-12-24)
- Fixed: a run could hang while starting. Added: the `plimsoll` command for pipelines.

## 0.1.0 (2026-12-23)
- The first release.
