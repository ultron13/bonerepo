# 2. Execution plane

How a test becomes running virtual users, and how it stops cleanly.

## Generator runtimes

Generators are **ephemeral containers created per run**, never long-lived
registered hosts. One interface, two implementations:

```python
class GeneratorRuntime(Protocol):
    def provision(self, plan: ExecutionPlan) -> list[GeneratorHandle]: ...
    def status(self, handles: list[GeneratorHandle]) -> list[GeneratorStatus]: ...
    def teardown(self, handles: list[GeneratorHandle]) -> None: ...
```

| | `DockerRuntime` | `KubernetesRuntime` |
| --- | --- | --- |
| Used for | Local development, small deployments | Production |
| Creates | Containers via the Docker socket | One pod for each generator, owned by nothing |
| Admission control | Host resources | Namespace `ResourceQuota` |
| Isolation | Container limits, a guard beside each that sets its network rules | Pod limits, a `NetworkPolicy` for each run |
| Cleanup | Removed by the worker when the run ends | The same, and a deadline of 24 hours if nobody does |

The **generator image is identical** in both. Only the launcher differs, which
is what keeps the local experience honest — a contributor running `make dev`
exercises the same agent, the same JMeter invocation, and the same metrics path
as production.

### Kubernetes specifics

- `restartPolicy: Never`. A restarted generator resets virtual-user state
  mid-test and silently corrupts the run. Pod loss must surface as capacity
  loss, never be papered over by the scheduler.
- Bare pods, and neither a `Job` nor a `Deployment`: both exist to replace a pod that
  is lost, which is what must not happen here.
- A pod's name comes from the run and its ordinal, so a second attempt to make it
  collides instead of doubling the load. It receives a short-lived, run-scoped token,
  not a long-lived registration secret.

Kubernetes already answers "which host has capacity?", so Plimsoll does not
reimplement it. There is no Redis-based capacity lock and no admin-provisioned
agent token in the normal path. See
[ADR-0003](../adr/0003-kubernetes-native-generators.md).

## Generator pools

A pool describes *where* generators can be created and the ceiling on them.

```
generator_pool
  runtime: docker | kubernetes
  config:  namespace, kubeconfig ref, node selector, image, resource requests
  max_generators
  max_vus_per_generator
```

`max_vus_per_generator` is per-engine and must be set honestly. **JMeter
allocates an OS thread per virtual user**, so a realistic ceiling is roughly
500–2,000 VUs per generator depending on heap and plan weight — not the 5,000
a goroutine-based engine could sustain. A 50,000-VU test therefore implies
roughly 25–50 generators. Capacity is `generators × max_vus_per_generator`,
declared by the pool, never assumed globally.

## The agent

`plimsoll-agent` runs inside every generator container and owns the local
lifecycle:

1. **Register** with the control plane using its run-scoped token and ordinal.
2. **Fetch the plan** — download the **staged bundle** the control plane built
   for this run, from object storage, using a short-lived pre-signed URL. The
   agent does not clone: a clone per generator would put the repository
   credential inside every container that runs a user-supplied plan, and a
   plan can read its own environment. The control plane clones once, where the
   credential already lives, and ships the result.

   The bundle holds the `.jmx` at the pinned commit SHA together with the CSV
   data files, `.properties`, and the `plimsoll.yaml` manifest, which resolve by
   relative path because they sit beside the `.jmx` in the repository
   ([script repositories](07-script-repos.md)). Plugins named in the manifest
   must already be present in the generator image or the organisation's plugin
   mirror — the agent never downloads plugins from the internet at run time.

   The archive is packed deterministically and its SHA-256 recorded on the run
   alongside the commit SHAs. The agent checks the digest before unpacking, so
   "every generator ran the same bytes" is a fact the run can state rather than
   an assumption it relies on.
3. **Resolve secrets** — variables injected in memory, never written to disk.
4. **Verify the target** against the policy a second time, immediately before
   traffic starts. The hosts are read out of the plan the agent is holding, not
   from a list recorded earlier: a remembered list and the plan about to run are
   exactly the two things that drift apart, and the drift favours the attacker.
   The check rejects and the generator exits; it never warns.
5. **Run JMeter** headless:
   `jmeter -n -t <plan>.jmx -l results.jtl -Jthreads=<n> -Jrampup=<s> -Jduration=<s>`,
   and `-Jschedule=…` when users arrive at a rate.
   Workload parameters are passed as properties; the plan is never rewritten.
6. **Stream measurements** — tail the JTL sample stream, fold into HDR
   histograms, ship sketches. See [the metrics pipeline](03-metrics-pipeline.md).
7. **Heartbeat** every 10 seconds over the control channel.
8. **Upload artifacts** — raw JTL and JMeter logs to object storage, through
   presigned `PUT` URLs the control plane signs one at a time. The key is built
   from the agent's own token, never from the name it sends, so a generator
   cannot write outside its own prefix. A failed upload is a warning, not a
   lost run.
9. **Report terminal state** and exit.

Agent states: `STARTING → FETCHING → READY → RUNNING → STOPPING → COMPLETED`,
with `FAILED` reachable from any of them.

Communication is **outbound only**, over TLS, via WebSocket to the control
plane. Generators in a locked-down network never need inbound connectivity.

## Workload model

A performance test combines plans, workload, duration, ramp, generators,
thresholds, and environment.

Load is a **number of virtual users**, or **new users at a rate**.

```
Total: 5,000 VUs          Login      10%    500
                          Browse     50%  2,500
                          Add cart   25%  1,250
                          Checkout   15%    750
                                    ────  ─────
                                    100%  5,000
```

Percentages must sum to 100 — validation rejects anything else rather than
silently normalising.

**Distribution across generators:** even, weighted, capacity-based, or manual.
Even is the default. The remainder from an uneven division is distributed one
VU at a time to the earliest generators, so totals always reconcile exactly.

**A number of users** has a linear ramp-up. Each waits for its answer before it asks again,
so a target that stalls is sent less just then.

**New users at a rate** keep arriving whatever the target does
([ADR-0012](../adr/0012-load-as-a-rate.md)). The workload has stages:

```json
"virtualUsers": 1000,
"durationSeconds": 330,
"arrivals": [
  { "perSecond": 50,  "seconds": 60,  "ramped": true },
  { "perSecond": 50,  "seconds": 180 },
  { "perSecond": 200, "seconds": 30 },
  { "perSecond": 50,  "seconds": 60 }
]
```

- `ramped` climbs or falls to the rate over the whole stage, from the one before it and at
  first from nothing. Without it the rate is there at once. So steps are stages one after
  another, a spike is a short high one, and a ramp-down ends at 0.
- The stages must take `durationSeconds` together. `rampUpSeconds` follows from them.
- One arrival goes through the plan once. With one request in the plan that is a rate of
  requests.
- `virtualUsers` is the most who may be under way at once, in all. Each generator has its
  part of it and sends the same part of the rate. One that has more than its part stops, and
  the run fails: "more users were under way at once than the test allows". Leave room for a
  stall: 50 a second for ten seconds is 500 users.
- The plan needs an [Open Model Thread Group](07-script-repos.md#a-plan-for-a-rate).
- After the last arrival the run waits 15 seconds for whoever is still under way.
- A generator from before this is refused: it would run the plan without a schedule.

Think time maps to JMeter Timers; pacing maps to Constant Throughput Timer;
parameterisation maps to CSV Data Set Config; transactions map to Transaction
Controllers.

**Data distribution.** A CSV replicated as-is to N generators means every generator
replays the same rows: the same people logging in from twenty-five machines at once, cache
hit rates inflated, uniqueness constraints violated. So the manifest says for each file how
it is shared out ([script repositories](07-script-repos.md#data-files)):

- **shared**: every generator has the whole file. The default.
- **partitioned**: every generator has rows of its own, and together they have all of them.
- **unique**: so does every virtual user, for the whole run.

Whether that can be kept is checked before the run starts, against the commit that will
run. The run pins what was promised, and each generator does its part of it when it has
fetched the bundle, from its place among the others and nothing else: which rows are whose
follows from the numbers, so nobody has to hand them out. It checks again first, with the
same code. A generator from before this could do it is refused, because it would send every
row and say nothing.

### A check run

`{"check": true}` when a run is started, "Check the plan" on a test's page, or
`plimsoll test run … --check`. **One user goes through the plan once**, and the run says
what was sent, what came back, and which assertion did not hold and why.

- It is a run like any other: the same commit, the same preflight, the same limits on where
  it may connect, the same isolation. It has one generator.
- The generator runs a copy of the plan. Whatever kind of thread group it has becomes an
  ordinary one with one user and one pass, and a recorder is added. What runs before and
  after the load (setUp and tearDown groups) stays as it is.
- It passes when nothing failed. The test's own limits are not looked at: they are about
  load. It takes at most five minutes, and no longer than the test itself.
- It is never a baseline, is not sent to Grafana, and tells no channel.
- The report has the first 100 steps, and up to 200 with ones that failed. Each text in it
  is cut at 8,000 characters. JMeter's own warnings and errors are in it too: a script that
  breaks says it only there.

**What is left out.** Stored values are replaced by their names. So is, by `[hidden]`, what
has the name of a secret: cookies, authorisation, and any field, parameter or header called
something like password, token, secret, session or API key. **A secret under another name is
shown** to whoever may read the run, for example a password from a data file that is sent as
`p2`. The full recording never leaves the generator.

## Execution plan

Produced once, immutable, snapshotted onto the run:

```json
{
  "runId": "run-2026-000123",
  "duration": 1800,
  "rampUp": 600,
  "rampDown": 300,
  "plans": [
    {
      "repo": "git@github.com:acme/checkout.git",
      "commitSha": "9f4c1e2a7b3d5e8f1a2b3c4d5e6f7a8b9c0d1e2f",
      "path": "perf/checkout.jmx",
      "users": 1000
    }
  ],
  "pool": "k8s-eu-west",
  "generators": [
    { "ordinal": 0, "users": 500 },
    { "ordinal": 1, "users": 500 }
  ],
  "slaRules": [ "..." ],
  "targetPolicyVersion": 7
}
```

The pinned `commitSha` is what makes historical runs reproducible. A branch
moving mid-run cannot change what executed.

## A run, from start to verdict

```mermaid
sequenceDiagram
    autonumber
    actor P as Person, pipeline or schedule
    participant A as api
    participant G as Git
    participant W as worker
    participant X as generators
    participant S as object storage
    participant T as system under test

    P->>A: start this test
    A->>G: which commit? read the plan
    A->>A: check plan, targets, limits, capacity
    A-->>P: refused, with every reason, or QUEUED
    Note over A: Snapshot kept: commit, load, limits, targets
    A->>W: run queued
    W->>G: fetch the plan once
    W->>S: one bundle, with its digest
    W->>X: make one for each share of the users
    W->>X: limit their network to what is permitted
    X->>A: connect with this run's token
    A-->>X: signed link, variables, permitted targets
    X->>S: fetch the bundle, check its digest
    X->>X: check the targets again
    X->>A: READY
    W->>X: START, once all are ready
    X->>T: load
    loop every five seconds
        X->>A: histogram sketches
        A->>W: to be merged and stored
    end
    X->>S: raw results and logs
    X->>A: how many samples it measured, whether it<br/>was short of processor, and COMPLETED
    W->>W: is everything here? then judge
    Note over W: Verdict: generators fit, nothing missing,<br/>limits, baseline
    W-->>P: notification, webhook, exported results,<br/>and a status on the commit
```

A schedule asks the worker, which starts the run by the same code and the same checks.
What the worker tells a generator goes through Redis and the socket that the generator
opened: nothing ever connects to a generator.

## Run state machine

```mermaid
stateDiagram-v2
    [*] --> QUEUED: a person, a pipeline or a schedule
    QUEUED --> ALLOCATING: a worker takes it
    ALLOCATING --> STARTING: generators made
    STARTING --> RUNNING: network limits in place, all agents READY
    RUNNING --> STOPPING: stop, target keeps failing, or over its time
    RUNNING --> COMPLETED: every generator is done
    STOPPING --> COMPLETED: load is down, results are in

    QUEUED --> FAILED: could not be queued
    ALLOCATING --> FAILED: not made in time
    STARTING --> FAILED: not ready in time, or limits not applied
    RUNNING --> FAILED: more capacity lost than allowed
    STOPPING --> FAILED: more capacity lost than allowed

    QUEUED --> CANCELLED
    ALLOCATING --> CANCELLED
    STARTING --> CANCELLED
    RUNNING --> CANCELLED
    STOPPING --> CANCELLED

    COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]

    note right of CANCELLED
        One run, or every run
        of the organisation at once
    end note
```

A run begins at `QUEUED`. `DRAFT`, `READY`, and `SCHEDULED` describe a
*performance test* — a definition that is edited, validated, and scheduled —
not a run, which exists only once someone has started one. The distinction
matters because a run is immutable: it carries a snapshot, and nothing about it
is edited after it is created. Scheduling produces a run when it fires; it is
not a state a run passes through.

### What starts by itself

```mermaid
flowchart TB
    DUE["A schedule is due"] --> HELD{"Taken by one worker<br/>for two minutes"}
    HELD --> WAS{"A run for this moment<br/>already exists?"}
    WAS -->|"yes: a worker died<br/>before saying so"| NEXT["Wait for its next time"]
    WAS -->|no| LATE{"More than 15<br/>minutes late?"}
    LATE -->|yes| TELL["Say why: on the test's page<br/>and in the project's channels"] --> NEXT
    LATE -->|no| WHO{"May its person<br/>still run tests?"}
    WHO -->|no| OFF["Turn it off, and say why"]
    WHO -->|yes| START{"Checks and limits"}
    START -->|pass| RUN["One run, unique for<br/>schedule and moment"] --> NEXT
    START -->|"fail"| AGAIN["Again in a minute"] --> DUE
```

Before `RUNNING` there is no load to wind down, so a stop is a cancel. Both
`stop` and `cancel` are idempotent, and both answer `200` on a run that has
already ended.

## Preflight validation

A run cannot start until all of these pass, and failures are reported together
with actionable messages rather than one at a time:

- Test references at least one plan, and each `ref` resolves to a commit
- Workload percentages sum to 100 and total VUs is greater than zero
- Pool capacity ≥ requested VUs
- Target hosts pass the [target policy](05-security.md)
- Required variables and secrets resolve
- SLA rules reference metrics that exist
- Target reachable: DNS → TCP → TLS → HTTP

Failing preflight leaves the run in `FAILED` with structured details, not a
generic error.

## Stopping and cancellation

```
stop requested → status STOPPING → agents signalled → VUs wind down
  → final sketches flushed → artifacts uploaded → generators torn down
  → status COMPLETED (stop) or CANCELLED (cancel)
```

`stop` requests a graceful wind-down and keeps results. `cancel` abandons the
run. Both are **idempotent**: stopping a stopped run returns `200` and does
nothing further.

### Stopping a failing target

A run also stops by itself when more than half of its requests fail for 30
seconds in a row. More load does not help a service that is down, and the run
nobody is watching is the one that would go on.

- Set per test: `stopOnErrorsPercent` (1 to 99, or `null` for never) and
  `stopOnErrorsSeconds` in the workload. A test that looks for where a service
  breaks turns it off.
- Judged over each five-second window from every generator, and every window in
  the streak must be bad. An average would let a short outage outvote a minute of
  good service, because refused connections come back so much faster than answers.
- At least ten requests must be in the streak.
- It winds down as a requested stop does. The results are kept, the run ends
  `COMPLETED`, and its verdict is `FAIL` with the reason, whatever its limits say.

A run accepted before this existed has no such setting in its snapshot, and runs
to its end.

## Failure handling

A generator can vanish at any moment. Heartbeat timeout marks it lost, and the
orchestrator computes capacity loss as a percentage of planned virtual users:

| Capacity lost | Default behaviour |
| --- | --- |
| Below threshold (default 10%) | Continue, record a run warning, annotate results |
| At or above threshold | Fail the run |

Configurable per test. Runs that continue degraded are marked as such — a result
produced with 82% of the intended load must never be silently compared against a
baseline produced with 100%.
