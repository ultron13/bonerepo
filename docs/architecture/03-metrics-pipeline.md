# 3. Metrics pipeline

From a JMeter sample to a number on a dashboard, without lying about it.

## The problem this pipeline exists to solve

One generator reports a p95 of 200 ms and another 2,000 ms. What is the
combined p95?

Somewhere between the two, and nothing in those numbers says where. Percentiles
are order statistics, not linear quantities: the answer depends on the shapes of
the underlying distributions, which is exactly the information a percentile
throws away. The average is only right by accident. It *is* right when every
generator reports the same value, which is why a test whose generators behave
alike cannot tell a correct merge from an average.

This matters because p95 is the number most teams put in their SLA. A load
testing tool that gets it wrong is worse than no tool, because it produces
confident wrong answers.

**The fix:** never summarise before merging. Agents ship *mergeable sketches*;
percentiles are computed once, at the end, from the merged distribution.

## Metric kinds

Every metric declares how it combines across generators. This is what makes
correctness mechanical rather than a matter of remembering.

| Kind | Examples | Merge rule |
| --- | --- | --- |
| `counter` | requests, errors, bytes | Sum |
| `gauge` | active virtual users | Sum across generators; last value within a generator |
| `histogram` | response time, latency, transaction duration | **Merge sketches**, then derive percentiles |

Deriving a percentile from anything other than a merged `histogram` is a bug.
The aggregation layer has no code path that accepts a pre-computed percentile
from a generator.

## Pipeline

```mermaid
flowchart TB
    subgraph GEN["each generator"]
        JM["JMeter<br/>results.jtl, a row for each sample"] --> AG["agent<br/>folds into a histogram for each<br/>transaction and five seconds"]
    end
    AG -->|"sketches, then how many<br/>samples there were"| API["api<br/>checks the token"]
    AG -->|"raw results, at the end"| STORE[("Object storage")]
    API --> RS[("Redis stream<br/>metrics.ingestion")]
    RS --> MW["worker: metrics<br/>MERGES sketches of all generators<br/>one writer for each run"]
    MW --> PG[("PostgreSQL<br/>merged windows")]
    MW -->|"announced once stored"| PUB[("Redis<br/>announcement")]
    PUB --> WS["api<br/>/ws/runs/{id}"] --> LIVE["Latest windows"]
    PG --> CH["worker: points of the charts<br/>every ten seconds, and at the end"] --> KEPT[("PostgreSQL<br/>run_timelines")]
    KEPT --> TL["api<br/>/runs/{id}/timeline"] --> CHARTS["Charts, live and afterwards"]

    PG --> WHOLE{"As many as the<br/>generators measured?"}
    API -->|"how many"| WHOLE
    WHOLE -->|"wait, five minutes at most"| PG
    WHOLE -->|yes| SLA["Limits and baseline,<br/>once all users are there"]
    WHOLE -->|"no: degraded,<br/>never a clean pass"| SLA
    API -->|"was it short of processor?"| FIT{"Were the generators<br/>the limit?"}
    FIT -->|"yes: inconclusive,<br/>before any limit"| SUM
    SLA --> SUM["Kept with the run:<br/>verdict, results, comparison"]
    SUM --> REP["Page · PDF · HTML · CSV"]
    SUM --> TELL["Notifications · webhooks · GitHub"]
    PG --> EXP["worker: exports"] --> INF["InfluxDB, for Grafana"]
```

### Why aggregate at the agent

At 5,000 virtual users a run produces millions of samples. Shipping raw samples
to the control plane would make the network the bottleneck and the database the
next one. The agent folds samples into histograms locally and emits one small
sketch per transaction per window. Bandwidth becomes a function of *transaction
count*, not request count — flat as load grows.

Raw per-sample fidelity is not lost: the complete JTL is uploaded to object
storage for deep-dive analysis and re-processing.

## HDR histograms

[HDR histograms](http://hdrhistogram.org/) record values in bucketed form at
configurable precision, and two histograms over the same range merge by adding
their bucket counts. Merging is associative and order-independent, so it works
across any number of generators arriving in any order.

- Range: 1 µs to 1 hour
- Precision: 3 significant figures (~0.1% error at any magnitude)
- Wire format: the standard compressed HDR encoding, base64 in the message
  envelope — a documented cross-language format, not a bespoke one

The precision trade is worth stating plainly: sketches are **not exact**.
A p95 is accurate to about 0.1% of its value. That is far better than the
error introduced by averaging, and unlike averaging the error is bounded and
known.

A percentile is the time within which **at least** that share of the requests was
done: the rank is rounded up. Of sixty requests the 99th percentile is the slowest,
because the one before it covers only 98.3%. No percentile is shown above the maximum beside it,
which is kept exactly.

## Aggregation windows

Agents emit at a 5-second base window, and the worker writes it. Those are kept
ninety days ([operations](../operations.md)). Rolling them up is planned, not
built:

| Window | Retention | Use |
| --- | --- | --- |
| 5 s | 7 days | Live dashboard, fine-grained analysis |
| 1 min | 180 days | Run comparison, trends |
| 5 min | 2 years | Long-term capacity trends |

Each window stores `count`, `error_count`, `min`, `max`, `sum`, and the merged
histogram sketch. Percentiles are derived from the sketch on read, never stored
as the source of truth — which means a percentile that was never requested at
run time can still be computed accurately later.

## Common metric schema

Engine-independent, so the UI never learns what JMeter is:

```sql
CREATE TABLE performance_metrics (
    time             TIMESTAMPTZ      NOT NULL,
    organization_id  UUID             NOT NULL,
    run_id           UUID             NOT NULL,
    metric_name      VARCHAR(255)     NOT NULL,
    metric_kind      VARCHAR(20)      NOT NULL,  -- counter | gauge | histogram
    entity_type      VARCHAR(100),               -- transaction | generator | run
    entity_id        VARCHAR(255),
    value            DOUBLE PRECISION,           -- counters and gauges
    sketch           BYTEA,                      -- histograms
    tags             JSONB
);
```

Exactly one of `value` or `sketch` is populated, determined by `metric_kind`.

`organization_id` is denormalised onto every row so the row-level-security
policy applies to the table directly ([data model](04-data-model.md)). It
is stamped by the metrics worker from the run — never accepted from an agent —
and carries no foreign key, keeping the hot insert path free of constraint
lookups.

## Sending results onward

An organisation can have its results sent to InfluxDB, for Grafana. The worker
does it, from the merged windows in PostgreSQL, so a percentile out there is
computed as it is here. `result_exports` holds how far each run has got towards
each destination; there is no queue to lose. During a run a window goes out about
fifteen seconds after it ends. When the run is over, all of it is sent once more,
which fills gaps and corrects windows that were completed late: the same point
written twice is one point. A destination that is away is retried, less and less
often, for a day after the run ends. [How to use it](../results-elsewhere.md).

## Live streaming

The worker announces each merged window through Redis once it is stored, and the API
passes it on over `/ws/runs/{runId}`. An announcement is not kept: whoever opens the page
later sees what follows, and the stored results when the run has ended.

WebSocket events: `metric`, and `run.status` when the run moves on.

Run-terminal events invalidate the corresponding TanStack Query caches so the UI
converges without polling.

## Transaction and error detail

**Individual transaction rows are not stored in PostgreSQL at v0.1.** A
30-minute run at 5,000 VUs generates hundreds of millions of them; storing each
one recreates the exact anti-pattern the architecture forbids.

Instead:

- **Aggregates** — per transaction, per window, in PostgreSQL
- **Errors** — grouped by `(error_code, message fingerprint, transaction)` with
  count, first seen, last seen, affected generators, and a bounded sample of
  full detail
- **Raw** — the complete JTL in object storage, downloadable and re-processable

Per-transaction drill-down in the UI arrives in v0.2 backed by the raw artifacts,
not by a transaction table.

### How a long run is judged

Its windows are read as a stream, one transaction after another, and merged in passing: into
the transaction, into all requests, and into the pieces of time that a comparison ranks.
What stays in memory does not depend on how long the run was. While it goes on, the merged
figures up to fifteen seconds ago are kept in Redis for an hour; the worker adds the next
minute to them, and so does whoever looks. They are lost without harm. At the end everything
is merged again from the database, with what came late, and only that is judged.

A worker counts an attempt to judge before it begins and where the others see it. After five
the run is closed with a verdict that says so.

### What is one request

What the plan names. JMeter also writes each hop of a redirect and each embedded resource, as
"Name-0", "Name-1". The agent leaves them out: the request before them has their time, and
fails with them. They stay in the raw results.

### What never got an answer

JMeter writes nothing for a request without an answer. An engine that is still there half a
minute after its load is over, has written nothing for 20 seconds, and has not logged that
the test is over, has users who wait. The agent says so, and the run is `FAIL`: how many wait
is not known, so no limit can say that they are few enough.

Users who are gone ask for nothing. When a run ends, its worker holds what was sent against
what was asked: how long each generator's engine was there, and how many users it had in each
window once all of them should have been. It looks at the windows that have nothing as well: was
everybody waiting, far longer than is usual? Too little is `INCONCLUSIVE`, unless a limit was
broken: [ADR-0016](../adr/0016-less-load-than-was-asked.md).

## Infrastructure metrics

### The generator itself

A saturated generator is a common cause of an apparently slow target. Every five seconds
each one looks at how much processor it used, and how often it was held back. It says so
once, at its end, with how many samples it measured. If it was short of processor for too
long, the run is `INCONCLUSIVE` whatever its limits say, and names the generator and when:
[ADR-0011](../adr/0011-when-the-generator-was-the-limit.md). `GET /runs/{id}/status` has
`watchedSeconds` and `starvedSeconds` for each generator.

A generator's clock may be wrong. Its times are moved to the control plane's before they
are put into windows, so windows of several generators lie on each other.

Memory, disk and network of a generator are not collected yet.

### The target

Target-side metrics arrive through monitor plugins — Prometheus and
OpenTelemetry first — normalised into the same schema.

## How a run went over time

The page draws response times, errors, throughput and active users, the same while a run
goes on and afterwards. `GET /runs/{id}/timeline` has what they are drawn from, for all
requests or for one `transaction`.

- **A point is a stretch of time**, five seconds in a test of up to twenty minutes and two
  minutes in one of eight hours: at most 240 for the length that was asked for. A test
  always has the same, so the live chart is the one that stays.
- **Its percentiles are one merge** of every window in it, never made from other points.
- **The worker makes them as the run goes on**, every ten seconds, from windows that ended
  at least fifteen seconds ago, and keeps them in `run_timelines`. What it has not made yet
  is made when somebody looks. So a page that is reloaded, or opened late, has everything
  from the beginning. When a run ends they are all made again, with whatever came late.
- **They stay with the run.** Windows are deleted after their retention, and a run keeps
  its charts. One from before charts were kept has them while its windows last.
- **Nothing is not nought.** A stretch in which no request came back has no response time,
  and the line stops. Its throughput is nought.
- **Active users** are JMeter's own count, the most at once in each stretch, added over
  generators. A generator from which nothing comes back keeps its last count for a minute.
- The fifty busiest transactions can be drawn. All of them are in the figures for all
  requests, and in the results.

In the last hour of an eight-hour run of ten transactions, 57,000 windows, the figures for
its charts were ready in 0.02 seconds, on two processors and without the way to the browser.
A test fails if that takes three.

## The steady part of a run

Users are added over the ramp-up. While they are, the target has less to do than was
asked of it, so figures over the whole run flatter it; and what a cold start costs is
counted against it. Limits and baselines use the **steady part**: from when the last user
had been started, to the end.

- It begins at the first five-second window after the ramp-up has passed on every
  generator. Each counts from its own first request, which it reports.
- It is one more merge of the same histograms, over fewer windows. No percentile is made
  from another.
- A transaction with less than a tenth of its requests there is judged over the whole run,
  and its limit says so. Signing in, once for each user, is the usual one.
- With fewer than a hundred requests there, and less than half of the run's, the whole run
  is judged, and the verdict says so. Otherwise a ramp-up nearly as long as its test would let
  the last few requests answer for thousands. The same goes for each transaction.
- Without a ramp-up, or in a run that ends before it is over, the whole run is judged. So
  are steps and spikes. A rate has a steady part when it climbs once and then stays.

Both are shown, in the page, the report and the table, and `GET /runs/{id}/metrics` has
the steady part under `steady`. What went wrong during the climb is still counted there
and listed under errors, but it does not break a limit.

Two runs are compared steady part with steady part. If one of them ended before this was
known, or has fewer than a hundred requests there, both are compared whole, and the page
says so. The same goes for each transaction.

## SLA evaluation

Rules are evaluated at run completion against merged data, never against a
single generator's view:

```json
{
  "metric": "transaction.p95",
  "entity": "Checkout",
  "operator": "<=",
  "value": 2000,
  "unit": "ms",
  "severity": "critical"
}
```

Outcome is `PASS`, `WARNING`, or `FAIL` per rule; the run takes the worst.
Runs that finished with degraded capacity are flagged, and a degraded run cannot
be promoted to a baseline.

## Baselines and comparison

A test has one baseline: a completed run that somebody is happy with. A degraded
run cannot be one, nor one that was stopped because its target was failing. A run
pins its test's baseline when it starts, like everything else it depends on, and is
compared with it when it ends. Any two finished runs can also be compared by hand.

Two runs of the same thing never measure the same numbers. A change is called
**worse** only when it is both:

- **big enough**: more than the tolerance, 10% unless you say otherwise. For a
  response time also more than 5 ms, and for errors half a point instead;
- **there throughout.** Each run is cut into up to twelve stretches of time. The
  worse run's stretches have to rank above the other's, moved up by the tolerance,
  further than chance would put them (Mann-Whitney, one in a hundred). One bad
  minute is not a slower release.

The run is worse when all its requests together are, when one transaction is by
twice the tolerance, or when a transaction that was measured before is gone. The
95th percentile, errors and throughput are judged; the median and 99th are shown.
Fewer than a hundred requests are not judged at all, and throughput is not when the
load was different.

On made-up runs whose speed varies by 3 to 5% from day to day, and by window within
a run, it called two runs of the same thing worse in 0 to 4 cases out of 100 with as
many as twenty transactions, and found a 30% slowdown in 82 to 92 of 100. It cannot
know how much *your* environment varies: compare a few runs of the same release
before turning the gate on, and raise the tolerance if they differ.

With a third of each run spent adding users, a 30% slowdown was found in 100 of 100 made-up
runs from the steady part and in 83 from the whole run. Neither called the same thing worse.

**With the gate on**, worse is a broken limit, called "No worse than run 41", and
`plimsoll` exits 1. A gate that cannot see does not open: when the load of the test
has changed, or there is too little to compare, the run fails as inconclusive
(exit 4) until a new baseline is chosen.

Percentiles come from each run's own merged histogram. The stretches are only
ranked, never averaged. They are kept with the run's results, so comparing does not
depend on windows that have since been deleted.

Throughput is requests over the time from the first request to the end of the last,
one span for every transaction of the run.

## Knowing that nothing is missing

A percentile of what arrived looks exactly like a percentile of everything. So
each generator, once JMeter has ended and its last window is sent, says how many
samples it measured, and the worker compares the sum with what is stored before it
judges the run. While they differ and the stream still has work on it, the run
waits, for five minutes at most. After that it is judged as degraded, with the
number missing: never a clean pass.

This catches a loss wherever it happens: an agent cut off for longer than its
outbox lasts, a stream trimmed because nobody was reading it, a message the
database refused. A generator older than this check says nothing, and is believed.

One worker at a time writes a run's windows. Several workers share the stream, and
without that, two halves of one window each find no row to add to.
