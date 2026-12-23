---
name: sla-and-ci-gate
description: "Change SLA rules, thresholds, units, verdicts, or how a CI pipeline reads a run's pass or fail."
---

# The verdict

`services/sla.py` is pure: rules and a merged summary in, verdict out. Keep it so, and test it without a run.

- A gate that cannot see must not open. No samples is FAIL. A rule whose transaction produced no data is shown as SKIPPED and counts as broken at its own severity.
- A degraded run is never a clean PASS.
- Severity WARNING gives WARNING; ERROR gives FAIL. The run takes the worst.
- Units are fixed in `plimsoll_contracts/performance_tests.py`: `ms`, `s`; `%`, `ratio`; `rps`, `tps`, `rpm`. An unknown one is refused when the rule is written.
- An outcome's `actual` stays in the measured unit, for programs. Its `detail` and the web page speak the unit the rule was written in, for people.
- `error_rate < 1` with no unit is refused: it means under 100%, which is always true.
- Validate when a rule is written, never when it is read, so old rules stay readable.
- The demo test's rules must pass against the demo target, or the first thing a new user sees is a failure.
