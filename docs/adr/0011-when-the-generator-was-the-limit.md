# ADR-0011 — When the generator was the limit

**Status:** Accepted · **Date:** 2026-12-26

## Context

A generator that is short of processor sends late and reads its clock late. Both look
like a slow target, and a release gets the blame. The usual advice is to keep a
generator under 70% or 80% of its processor.

We measured it: a target that always answers after 50 ms, and a generator with a thread
for each user, held to a part of a processor. Each line is five seconds.

| Processor, of its limit | Held back, of all tenths of a second | Read as p95 | As p99 |
| --- | --- | --- | --- |
| 18% | 0% | 51 ms | 52 ms |
| 65% | 0% | 51 ms | 53 ms |
| 39% | 12% | 53 ms | 98 ms |
| 48% | 18% | **87 ms** | 100 ms |
| **41%** | 24% | **97 ms** | 100 ms |
| 86% | 0% to 4% | 57 ms | 62 ms |
| 95% | 62% | **111 ms** | 160 ms |
| 100% | 100% | **498 ms** | 709 ms |

An average hides it. The kernel gives a container its share for each tenth of a second,
and a burst that uses it up waits for the next: that costs up to 100 ms, at two fifths of
the limit. A machine kept fully busy by others did no harm by itself (p95 of 53 ms) as
long as the generator had its turn. When it waited over half of the time, p95 read 58 ms
to 69 ms.

## Decision

**The generator says how often it was held back, and a run in which that happened too
much is `INCONCLUSIVE`.** Every five seconds, from the first request on, it reads its own
control group. It was short of processor in those seconds if one of these is so:

- it was held at its limit in 15% of all periods;
- something in it was ready to run and waiting for half of the time, where the kernel
  says so (`cpu.pressure`);
- it used 90% of what it may.

A run is inconclusive when one generator was short for ten seconds and for 5% of the time
that it measured. A 95th percentile leaves out 5%.

That goes before every limit. A limit that looks broken may be the generator's doing, so
the command exits 4 and not 1. A run that was stopped because its target kept failing is
the exception: refused requests are not a slow generator.

**Clocks are corrected, by one amount for each run.** The control plane says what time it
has when a generator registers and at every heartbeat. Over a second off, and the
difference is added to every time it measures. If its clock is changed while the run goes
on, by more than two seconds, the run is inconclusive too: rates cannot be told.

## Consequences

- A run on a generator that is too small stops being a pass. The way out is in the
  message: more generators, or a higher CPU limit.
- A few unlucky seconds do not spoil a long run, and are shown with each generator.
- Between 10% and 15% held back, a 99th percentile can already be wrong while the 95th is
  right. A generator at 85% reads up to a tenth or two too much. Neither is flagged.
- Raw files keep the generator's own times.
- Where the kernel says nothing, nothing is claimed: `watchedSeconds` is 0.
- `sla_result` has a fourth word. A command older than this exits 1 for a broken limit,
  with the reason beside it.

The figures come from [`scripts/starvation`](../../scripts/starvation/measure.py), whose
generator is a small stand-in for JMeter, on one machine with two processors. The
integration tests run the real JMeter twice against the same target, once with its
processor taken away for twenty seconds, and expect these two answers.
