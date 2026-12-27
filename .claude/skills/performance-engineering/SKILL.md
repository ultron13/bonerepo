---
name: performance-engineering
description: "Work as Plimsoll's QA or performance engineer: check that a result is true, measure capacity or false-alarm rates, design a load, soak or regression test of Plimsoll itself, or review a feature for daily testing use."
---

# Proving a number

People release software on these numbers. A plausible wrong one is the worst outcome.

- **Know the answer first.** Make samples whose percentile, rate and error count you know, or a target with a fixed delay. A test that only checks "more than zero" let throughput read a third too low.
- **Compare with the raw files.** Every generator's `results.jtl` is complete; the product must agree with them all together.
- **Two of everything.** Two workers, two generators, two runs at once. One worker at a time hid a fault that lost whole batches.
- **Try the awkward sizes:** ten seconds, eight hours, one request, two thousand names, a name of five hundred characters, a generator whose clock is wrong.
- **Measure both mistakes** of anything that judges: how often it cries wolf on two runs of the same thing, and how often it misses a real change. State both, with the variation you assumed.
- **Users or a rate?** A fixed number of users stops asking while the target stalls, and hides it. To see a stall, send new users at a rate: branch `arrivals` of the script fixture against `/stalls` of the demo target, which answers nobody for ten seconds of thirty.
- **Say what limits a figure.** Users for each generator depend on the plan, the CPU and the target. Give all three, and the script that measured it. No capacity figure without one.
- **Was it the generator?** Average CPU does not tell: held back at 41% of its limit, one read 50 ms as 97. `apps/agent/plimsoll_agent/capacity.py` looks at how often it waited. A change to those figures starts with `scripts/starvation/measure.py` and ends in ADR-0011.

## Testing Plimsoll itself

- Fake agents that speak the real protocol with known sketches cost little and reach hundreds of generators. Assert *stored equals sent*.
- `images/demo-target/` is one slow process: fine for a demo, useless as a target for capacity.
- Break things on purpose while it runs: a worker, the API, Redis, the database. The run ends honestly every time: whole, or saying what is missing.
- Load only targets you own.
