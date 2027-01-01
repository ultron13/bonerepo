# Where to look

In this order, and deepest in 1 to 4.

## 1. Are the results true?
Follow a measurement from JMeter's output to the screen, the report, the CSV, the CLI exit code and the commit status: `apps/agent/plimsoll_agent/` (`jtl.py`, `aggregation.py`, `clock.py`), then `apps/worker/plimsoll_worker/` (`metrics.py`, `verdicts.py`), then `apps/api/plimsoll_api/` (`services/results.py`, `services/sla.py`, `services/comparison.py`, `services/timeline.py`), then `packages/cli`.

- Work out a small run's percentiles, error rate and throughput independently from the raw JTL. Does every surface agree, with one generator and with several?
- Is a percentile averaged anywhere, or computed from already rounded values?
- What happens to the figures when a generator dies, a message arrives twice, late or never, or clocks differ?
- Can a run be reported as PASS when it had no samples, lost data, a limit that was never evaluated, or generators that were the bottleneck?
- Does the run use exactly what was approved? Look for anything read from mutable configuration after the snapshot is taken.

## 2. Can load reach something it should not?
Target policy in `packages/contracts/python/plimsoll_contracts` (`targets.py`, `elements.py`, `jmx.py`), `services/preflight.py`, `services/limits.py`, the agent's `targets.py`, and the network limits in `apps/worker/plimsoll_worker/runtime`.

- Try to get round it: redirects, DNS that changes after the check, IPv6, unusual address formats, JMeter variables and functions, included files, data files, scripted elements, an embedded proxy.
- Do the network limits hold on both Docker and Kubernetes, and are they in place before the first request? What happens on a cluster whose network plugin ignores NetworkPolicy?
- Assume the test plan is hostile. What can it read or reach from inside the generator?

## 3. Can one customer reach another's data, or do more than their role allows?
`db/session.py`, `db/reach.py`, `security/`, the row-level security in the migrations, and every router.

- List every route with the permission it needs and how it is scoped. Report any without a guard, or without a test for a refusal.
- With the application's filters ignored, does the database alone still keep organisations apart? Check every table, every `SECURITY DEFINER` function, and which database role each process uses.
- Check the paths that are not ordinary requests: WebSocket, worker, exports, object storage links, webhooks, notifications, schedules, idempotency keys, the agent's channel.
- Give extra attention to access that is narrower than an organisation: projects, their secrets and their API keys. Compare it with `docs/architecture/08-project-access.md`, which says what is built.
- Sessions, single sign-on, refresh tokens, removing a user, outbound requests (SSRF), secrets in logs and artifacts.

## 4. Does every run end properly, whatever breaks?
`reconciler.py`, `guard.py`, `safety.py`, `schedules.py`, `maintenance.py`, `messaging.py`, `services/starting.py`, and both runtimes.

- Draw the run's state machine **from the code**. For each state: what moves it on, what if that never comes, and can two processes move it at once?
- On the local stack, during a run, kill in turn: a worker, a generator, Redis, PostgreSQL, the object store, the API. Record the run's final state, what was left behind, and whether the result was honest about it.
- Run two workers. Look for double starts, double stops, duplicate schedules, lost messages and generators left running.
- Does "stop every run" really stop the traffic, and how quickly?

## 5. What breaks first as it grows?
Do not claim a capacity you did not measure, or repeat one without its evidence.

- For ingestion, live view, results queries, reports and the reconciler: what does the work grow with? Give the arithmetic for 10,000 users, 20 generators, 50 transactions and one hour, and name the first limit it would hit.
- Check the heaviest queries with `EXPLAIN` on generated data. Look for missing indexes, N+1 queries, and anything that grows for ever.
- Propose the smallest benchmark that would settle each open question.

## 6. Can somebody run it?
Install, upgrade, roll back, back up and restore, from the documents alone.

- The Helm chart, health probes, migrations with old code still running, key rotation, whether each alert would fire, and whether its instructions work.
- The release and supply chain: workflow permissions, pinning, signatures, `uv.lock` and the web lockfile, and licences that conflict with Apache-2.0. Use the project's own scanners and report their real output.

## 7. Can people use it, and can others maintain it?
- In a browser, go from signing in to reading a result. Look for dead ends, errors that do not say what to do, stale data, keyboard and screen-reader problems, and actions a role can see but not perform.
- In the code, report only what will cause a bug or slow a new contributor. No style remarks that a linter would make.

## Faults this project has had before

Its own history shows a pattern. Search for more of the same:

- **Something exists but nothing is wired to it**: a field nothing sets, a table no code uses, an event nothing publishes, a setting nothing reads.
- **A test that passes for the wrong reason**, or skips on the very failure it was written for. For the tests guarding areas 1 to 4, break the code in your clone and confirm that the right test fails. Restore it afterwards.
- **A refusal that only reached a log line**, such as a store rejecting a rule while everything looked healthy.
- **"Verified" meaning only that a file was valid**, not that the behaviour worked.
- **A step that has to work before the end can be written**, or before a deadline is looked at: removing what ran, asking a cluster, sending a message.
- **Waiting for somebody else's server while holding what everybody shares**: a database connection, a place in a queue, a worker's slot.
- **Something that grows without a limit.**

Items marked "closed" in `docs/enterprise-readiness.md` are worth attacking again.
