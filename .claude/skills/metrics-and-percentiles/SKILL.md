---
name: metrics-and-percentiles
description: "Change anything that measures or reports performance: JTL parsing, HDR histograms, merging, ingestion, live windows, run summaries, throughput or error rates. Use when a number looks wrong."
---

# Measuring correctly

JTL → per-window HDR histogram in the agent → Redis stream → worker merges → database → API and web.

- **Never average percentiles**, across generators, windows or transactions. Merge the sketches, then read the percentile once.
- **Read one with `percentile()` only.** The library's own rounds the rank to the nearest, which is one too low for few requests. Give it `slowest` wherever the maximum is shown beside it.
- **Transaction controllers are groups, not requests.** They appear as rows flagged `controller` and are left out of the overall figure, or every request inside one counts twice. "Generate parent sample" changes nothing here: JMeter 5.6.3 writes the requests after the transaction, whatever its manual suggests. An audit took the manual's word and reported a fault that was not there. Ask JMeter itself: `apps/api/tests/integration/test_honest_verdicts.py`.
- **Never hold a run's windows.** `apps/api/plimsoll_api/services/folding.py` reads them as a stream, one name after another, and unpacks each once; an unpacked sketch is 200 kB. `Fold` is for a run that ended, `Running` for one that goes on, kept in Redis between two looks and worth nothing more than the time to make it again. Both have to say the same: `apps/api/tests/unit/test_folding.py` holds them against every single time.
- **A step is not a request.** JMeter writes the hops of a redirect and the resources of a page after their request, as "Name-0", "Name-1". `apps/agent/plimsoll_agent/transactions.py` leaves them out. Do not turn `subresults` off instead: the requests of a parent transaction are subresults too.
- **What is in no result is not known to be good.** JMeter writes nothing for a request that never got an answer. The agent says `unanswered` when it had to end an engine that was silent and not done, and `apps/api/plimsoll_api/services/presence.py` looks for the time in which nothing came back.
- **The overall row comes from the merged distribution** of all requests, not from the transaction rows.
- **Who prepares is none of the load.** Users of a set-up or tear-down group count as none (`Sample.aside`), and the load begins with the first request of another. JMeter's `allThreads` is from when the answer came, so near the end the agent takes the number from before.
- **Ingest exactly once in effect.** Streams redeliver; `metric_receipts` is what stops a repeat from counting.
- **Hold the run before writing its windows** (`claim_runs`). Two workers read one stream, and locking a row does not help while there is no row.
- **A batch is many runs.** Only the message that cannot be written may be dropped, and `plimsoll_metric_messages_dropped_total` counts it.
- **Results prove they are whole.** Each generator ends with how many it measured; the worker compares that with what is stored, and says "incomplete" rather than pass. A new way to lose a measurement must still show up there. Both counts come from the file that JMeter wrote, so one that never got into it shows in neither: that is why `apps/agent/plimsoll_agent/execution.py` stops before the disk is full.
- **Labels are anybody's text.** They pass through `clip_label` before they are a key or a column.
- **Rates share one span**, from the first request to the end of the last. Rounded to windows, short runs read a third too low; over its own span, a rare request looks frequent.
- **A finished run is read from what it kept** (`results`, `stretches`, `comparison` in its summary), never recomputed.
- **Units:** latency in milliseconds, error rate as a ratio from 0 to 1, throughput per second. Convert only for display.
- **Two parts.** `RunMetricsResponse` is the whole run and `steady` what came after the ramp-up. Whatever judges uses `.judged()`; whatever counts or reconciles uses the whole. Compare like with like: a run may have no steady part.
- **Charts** come from `services/timeline.py`: each point is one merge of its windows, made by the worker into `run_timelines` as the run goes on and again at its end. Never compute them in the page, and never make a wide point from narrow ones. Opening a long run has a time limit, in `apps/worker/tests/integration/test_timelines.py`.
- **One clock.** The agent moves every time to the control plane's, by an amount that is fixed before the load begins. Raw files keep their own.
- **Late data matters.** Drain what the agents sent before writing the verdict.

- Results leave for InfluxDB through `exporting/influx.py`, from merged rows only, under JMeter's names. A new field there is a new column on somebody's dashboard: add, never rename. `make grafana-test` compares both ends.

## Checking a number

Take the raw `results.jtl` files of every generator, drop controller rows, sort the elapsed times together, and read the percentile. The product should agree to within HDR precision. Test with *different* distributions on each generator: two that share the same p95 merge to that same p95, so such a test cannot tell a correct merge from an average. Check the median too, and let each generator be the slow one in turn: a merge that forgets all but the last passes a high percentile whenever the slow one comes last.
