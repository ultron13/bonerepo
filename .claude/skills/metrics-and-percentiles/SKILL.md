---
name: metrics-and-percentiles
description: "Change anything that measures or reports performance: JTL parsing, HDR histograms, merging, ingestion, live windows, run summaries, throughput or error rates. Use when a number looks wrong."
---

# Measuring correctly

JTL → per-window HDR histogram in the agent → Redis stream → worker merges → database → API and web.

- **Never average percentiles**, across generators, windows or transactions. Merge the sketches, then read the percentile once.
- **Transaction controllers are groups, not requests.** They appear as rows flagged `controller` and are left out of the overall figure, or every request inside one counts twice.
- **The overall row comes from the merged distribution** of all requests, not from the transaction rows.
- **Ingest exactly once in effect.** Streams redeliver; `metric_receipts` is what stops a repeat from counting.
- **Units:** latency in milliseconds, error rate as a ratio from 0 to 1, throughput per second. Convert only for display.
- **Late data matters.** Drain what the agents sent before writing the verdict.

- Results leave for InfluxDB through `exporting/influx.py`, from merged rows only, under JMeter's names. A new field there is a new column on somebody's dashboard: add, never rename. `make grafana-test` compares both ends.

## Checking a number

Take the raw `results.jtl` files of every generator, drop controller rows, sort the elapsed times together, and read the percentile. The product should agree to within HDR precision. Test with *different* distributions on each generator: two that share the same p95 merge to that same p95, so such a test cannot tell a correct merge from an average.
