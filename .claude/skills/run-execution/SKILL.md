---
name: run-execution
description: "Change how a run starts, executes, stops, recovers or ends: the worker reconciler, leases, generator runtimes for Docker or Kubernetes, the plimsoll-agent, its WebSocket protocol, or JMeter invocation."
---

# Changing how runs execute

The API records intent and queues. The worker (`apps/worker/plimsoll_worker/`) reconciles one task per run. The agent (`apps/agent/plimsoll_agent/`) runs JMeter inside each generator.

## What must stay true

- **No virtual users in the API process.**
- **Limits before load.** `limit_egress` returns before START is sent, or the run fails and says why. It is asked again on every tick, and adds addresses without taking any away.
- **Generators never restart.** A lost one is lost capacity: the run fails or is marked degraded, never quietly topped up.
- **Every run ends.** Each non-terminal state needs a deadline. Ask what happens if this message never arrives. A deadline counts from a time that no retry writes again: one did, and its test used a stand-in for the database that did not. Test a deadline against PostgreSQL, over several tries (`apps/worker/tests/integration/test_allocating.py`). Nothing that can fail for ever may stand before writing the end: `_reap` answers whether the generators are gone, and never raises for a runtime that is away.
- **A generator's status only moves forwards.** It runs before the worker has recorded its container, and says READY once. A write that takes that back strands the run in STARTING.
- **Status and verdict are written together.** A pipeline that polls must never see COMPLETED without a verdict.
- **A verdict waits for its measurements.** A run is judged when what its generators say they measured is stored, or after `MISSING_LIMIT_SECONDS` as incomplete, which a pipeline reads as inconclusive.
- **Attempts are counted outside the process.** One that is killed for its memory forgets what it counted, and tries for ever.
- **Stop and cancel are idempotent**, and say 200 when repeated.
- **Stopping early is judged window by window**, never by the average: refused connections come far faster than answers, so a short outage would outvote a minute of good service.
- **One way to start.** `apps/api/plimsoll_api/services/starting.py` is it, for a person, a pipeline and a schedule. Checks and limits belong there, not in the router.
- **A schedule starts one run for each of its times.** `(schedule_id, scheduled_for)` is unique; the claim in `apps/worker/plimsoll_worker/schedules.py` only saves work. When it is due is `apps/api/plimsoll_api/scheduling.py`, which is pure: test the days the clocks change there.
- **Somebody else's server keeps nobody waiting.** What waits for one goes through `apps/worker/plimsoll_worker/apart.py`: a task each, and a limit for each receiver where one could take every place.
- **The snapshot is the input.** Execute from `configuration_snapshot`, never from the test as it is now.

## Failure cases to test

| Event | Expected |
| --- | --- |
| Worker killed mid-run | Redis lease lapses; another worker picks the run up; it completes |
| Redis does not answer a renewal | It is asked again. The work stops when the lease lapses or another worker has it, so a run never has two (`_with_lease`) |
| Redis or the database gone for a moment | The loop begins again and the work that was under way goes on, once: `_Held` outlives the loop, and the lease is held by the process and not by the machine |
| A worker lets go of a run while it makes its generators | It waits for the call that is under way, since nobody can stop a thread. Whoever has the run next takes over what was made meanwhile, and fails only for its own reasons |
| API restarted | The agent's `Link` reconnects and resends unacknowledged frames; `seq` and `metric_receipts` stop double counting |
| Control plane gone longer than `CONTROL_LOST_SECONDS` | The agent stops its own load: nobody can tell it to |
| The target fails most requests, for long enough | The worker stops the load, keeps the results, and the verdict is FAIL (`safety.py`) |
| JMeter hangs | Killed at its deadline, and the run says why |

`CONTROL_LOST_SECONDS` lives in `plimsoll_contracts/agent.py` because both ends must agree.

## A check run

`snapshot["check"]`: one user, once (`docs/architecture/02-execution-plane.md`). It is an ordinary run with another workload, `WorkloadSpec.for_a_check`, so it passes every gate a run passes. `plan.once` rewrites the agent's copy of the plan, `check.py` reads what the recorder wrote. Before a text goes in the report it is scrubbed, then `hide`den, then cut, in that order. A new thing to show goes through all three. The recording stays in the container. Whatever looks at finished runs (exports, notifications, baselines, charts) has to leave checks out.

What a target answers is input. A pattern that looks through it is tried on 250 kB made to be slow.

## Users, or a rate

`arrivals` in the workload is load as stages (`plimsoll_contracts/arrivals.py`, ADR-0012). `packages/executor-sdk/plimsoll_executor/jmeter.py` alone writes JMeter's schedule: long stages in pieces, because JMeter holds every arrival of one in memory, and a pause at the end, because it cuts off whoever is under way. `virtualUsers` is then the most at once. JMeter does not hold it, so `execution.py` does: by the results, and by counting threads, since a target that answers nobody writes none.

An image that lacks something a run needs says nothing by itself. Add a word to `Register.supports` and refuse the old one in `routers/agent.py`.

## Runtimes

`runtime/docker.py` and `runtime/kubernetes.py` implement `runtime/base.py`. Change both or explain why not. Containers drop every capability, set no-new-privileges, and have CPU, memory, process and disk limits. The disk is held twice: the agent stops by itself at nine tenths and says why, and `over_disk` holds a plan that ended its agent. The words that tell an eviction for this from one of a full node are the kubelet's (`pkg/kubelet/eviction/eviction_manager.go`). A pod gets no service-account token. **What a run has in the cluster belongs to no one worker**: they look after it in turn, so read what is there and add to it, and never write it whole from what one process remembers. Names derive from run and ordinal, so a repeated create collides instead of doubling the load.

Stored values reach JMeter through a pipe (`private_input`), never `-J`: JMeter logs every `-J` with its value, and the log is an artifact. Anything new that leaves a generator as text goes through `scrub.py` first.

An agent is outside the trust boundary. Take the organisation and run from its token, never from a frame, and never give it a database, Redis or object-store credential.
