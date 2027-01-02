---
name: sla-and-ci-gate
description: "Change SLA rules, thresholds, baselines, run comparison, units, verdicts, or how a CI pipeline reads a run's pass or fail."
---

# The verdict

`services/sla.py` is pure: rules and a merged summary in, verdict out. Keep it so, and test it without a run.

- A gate that cannot see must not open. No samples is FAIL. A rule whose transaction produced no data is shown as SKIPPED and counts as broken at its own severity.
- A degraded run is never a clean PASS.
- Limits are held against the steady part. A transaction made mostly while users are added is judged over the whole run and says so (`wholeRun`), or a limit on signing in would find nothing. So is a run whose steady part is a handful of requests (`steady.judged`): an audit had 6 of 1,194 decide.
- `INCONCLUSIVE` goes before every limit: the generators were the limit, or a clock was changed (`services/capacity.py`). Only a run that was stopped because its target kept failing, or that ended with users still waiting for an answer, is FAIL all the same.
- Less load than was asked is `INCONCLUSIVE` too, but goes after the limits: one that was broken under less stays FAIL (`capacity.less_than_asked`, ADR-0016). Whatever else can make a load smaller has to show up there. An audit found a clean PASS for 3 of 100 users, and the next one a PASS for a target that hung for 45 of 60 seconds: **what never came leaves no figure**, so `apps/api/plimsoll_api/services/presence.py` goes through the windows that should have a result and not through those that have.
- A baseline is one more rule, made in `services/baselines.py` after the others. Not comparable is SKIPPED and FAIL, which the command reports as inconclusive.
- `services/comparison.py` decides "worse". **Measure any change to it** both ways, on runs whose answer is known: false alarms on two of the same (at most 1 in 20) and how often a 30% slowdown is found. `apps/api/tests/unit/test_comparison.py` makes such runs. A gate that cries wolf is switched off.
- Severity WARNING gives WARNING; ERROR gives FAIL. The run takes the worst.
- Units are fixed in `plimsoll_contracts/performance_tests.py`: `ms`, `s`; `%`, `ratio`; `rps`, `tps`, `rpm`. An unknown one is refused when the rule is written.
- An outcome's `actual` stays in the measured unit, for programs. Its `detail` and the web page speak the unit the rule was written in, for people.
- `error_rate < 1` with no unit is refused: it means under 100%, which is always true.
- Validate when a rule is written, never when it is read, so old rules stay readable.
- Changing a test's rules writes them to the audit log, before and after. Loosening a limit is how a failing release passes, so keep that answerable.
- The web form's metrics, units and words are in `apps/web/src/lib/rules.ts`. A new metric or unit goes there too. A rule's generated name must follow its numbers, or the results lie.
- The `plimsoll` command (`packages/cli`) turns a run into an exit code in `plimsoll_cli/outcome.py`: 0 passed, 1 a limit was broken, 3 could not run, 4 inconclusive. Pipelines branch on these numbers, so none ever changes meaning. A new way for a run to end gets a case there and in `docs/cli.md`.
- The command must never leave load behind: giving up, losing the control plane, and a cancelled build all cancel the run it started, and say so when they could not.
- A pass must be for what was asked. `--ref` is checked against the ref in the snapshot, and a test allows it only with `allowRunRef`: choosing the commit is choosing a program that can read stored variables.
- `examples/jenkins` is what people copy, and `make jenkins-test` runs those very files on a real Jenkins. Change them there and nowhere else.
- The demo test's rules must pass against the demo target, or the first thing a new user sees is a failure.
