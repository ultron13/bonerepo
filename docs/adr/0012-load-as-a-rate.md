# ADR-0012 — Load as a rate

**Status:** Accepted · **Date:** 2026-12-26

## Context

With a number of virtual users, each waits for its answer before it asks again. When the
target stalls for ten seconds, a hundred users send nothing for ten seconds and write down
one slow request each. The results show a hundred slow requests among many thousands, and
the 99th percentile may show none. Real people do not know of each other: they keep coming.

People also ask for steps, to find where a service breaks, and for spikes.

## Decision

**New users arrive at a rate, in stages.** A test has `arrivals`: stages with a rate, a
length, and whether the rate is reached at once or little by little. One arrival goes
through the plan once and leaves. A steady rate, steps, a spike and a ramp-down are all the
same few numbers.

**JMeter's own Open Model Thread Group sends them.** The plan says `${__P(schedule)}` where
its schedule goes, as it says `${__P(threads)}` elsewhere, and is never rewritten. The same
file runs on a laptop with `-Jschedule=…`. We refused:

- the Custom Thread Groups plugin. It has steps and spikes, but a plugin has to be
  installed and locked in every image, and JMeter has had this built in since 5.5;
- Constant Throughput Timer. It holds users back to a rate. It cannot send while they all
  wait, which is the case that matters.

**`virtualUsers` becomes the most who may be under way at once.** JMeter has no such limit
and starts another user whatever becomes of the rest. Without one, a stalled target makes
one generator start tens of thousands of threads, and the limits of a project and a pool,
which count users, mean nothing. The generator counts them every second, in its results and
by its threads, because a target that answers nobody writes no results. Above the limit it
stops, and the run fails and says why.

**A rate that was not sent is said.** Each generator reports how many users it was to start
and how many it did in time. More than 5% short, and the run is `INCONCLUSIVE`
([ADR-0011](0011-when-the-generator-was-the-limit.md)).

## Consequences

- A stall is in the percentiles. A test that is changed from users to a rate can fail on a
  service that is as good as it was.
- The rate is of users, not of requests. A plan with one request sends as many requests as
  users; one with five sends five times as many. We say so instead of guessing.
- They arrive at random moments, so one second has more than the next. Over ten seconds at
  50 a second, about 500. Several generators that sent evenly would all send at the same
  instant.
- Every arrival is somebody new, who opens a connection of its own. That is more work for
  the target and the generator than a user who stays.
- The limit has to leave room for a stall: rate times the seconds to live through. The
  check before a run says how long that is.
- Fifteen seconds are added at the end for whoever is still waiting. After that JMeter cuts
  them off, and their requests count as failed.
- Only a climb to a rate that then stays has a steady part. Steps and spikes are judged over
  the whole run.
- Steps in a *number* of users, and `unique` data files with a rate, are not there.
- JMeter calls this thread group experimental. Its schedule is written in one place,
  `packages/executor-sdk/plimsoll_executor/jmeter.py`.
