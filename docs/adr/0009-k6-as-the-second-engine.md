# ADR-0009 — k6 as the second engine, kept apart

**Status:** Proposed · **Date:** 2026-12-25 · **Builds on**
[ADR-0006](0006-jmeter-first-executor.md)

## Context

JMeter has not had a release for almost three years, uses a thread for each user, and
its plans are hard to review. Teams that write tests as code want k6 or Locust. The
executor interface was made for this, and has had one implementation, so JMeter's
shape has leaked: the agent names JMeter's executor and results reader directly.

## Decision

- **k6 first.** Its scripts run inside an engine without general access to sockets or
  processes, so limits set on it mean something. Locust's are plain Python.
- **Unmodified, as a separate process, in an image of its own that people choose.**
  k6 is AGPL-3.0. Plimsoll stays Apache-2.0, the default image contains no k6, and we
  write no extension that links into it. The image carries the licence and says where
  the source is. A lawyer reads this before we publish that image.
- **Raw samples only.** An engine's own percentiles are never used. Samples go into
  the same histograms as JMeter's ([ADR-0004](0004-hdr-histogram-metric-merging.md)).
- **Plimsoll keeps the verdict.** k6's thresholds are off.
- **A script declares its targets** in the manifest, and declaring none is refused.
  Reading a program does not tell you where it will connect, so this waits for
  network limits made for each run.

## Order

1. Network limits for each run, on Kubernetes and on Docker.
2. The executor interface without JMeter in it, and no change in behaviour.
3. A trial of k6: which connections its own limits miss, and what reading its results
   costs.
4. The executor and the image.

## Consequences

- A second image to build, scan and sign.
- Some companies refuse AGPL software altogether. They lose nothing.

**Rejected: Locust first.** Easier licence, harder to contain.
**Rejected: Taurus over many engines.** It would sit where our worker sits.
