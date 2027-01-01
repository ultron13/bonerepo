# 5. Security architecture

The reporting policy and responsible-use statement live in
[SECURITY.md](../../SECURITY.md). This document covers how the controls work.

## Threat model

Plimsoll is unusual: its normal operation is indistinguishable from an attack
except by authorisation. Three properties follow.

1. **The platform can be weaponised.** A distributed, API-triggerable,
   schedulable traffic generator pointed at a system you do not own is a DDoS
   tool. Target authorisation is a core feature, not a compliance checkbox.
2. **Test plans are untrusted input.** A `.jmx` is executable configuration
   supplied by a user, running in a container that holds credentials. Treat it
   as hostile.
3. **Generators are untrusted workers.** They run outside the control plane's
   trust boundary, can be lost or duplicated, and must never be able to escalate
   into it.

## Target policy

The control that separates a load test from an attack.

```mermaid
flowchart TB
    A["Run requested"] --> R["Read the plan at its commit:<br/>targets, and what it is made of"]
    O["Organisation permits"] --> N["What both permit"]
    PR["Project permits"] --> N
    N --> C{"1 · api<br/>targets permitted? elements known?<br/>within users and duration?"}
    R --> C
    C -->|no| D["Refused, with every reason"]
    C -->|yes| E["Kept with the run:<br/>the list, its version, the targets"]
    E --> NET{"2 · network<br/>limits in place?"}
    NET -->|no| H["Run fails, and nothing was sent"]
    NET -->|yes| G{"3 · agent<br/>reads the plan it holds,<br/>and asks again"}
    G -->|no| H
    G -->|yes| I["Traffic begins"]
    I -.->|"anywhere else,<br/>at any time"| X["Dropped by the network"]
```

- Allowlists hold hostnames, domain suffixes, and CIDR ranges per organisation.
- **Empty allowlist means no runs.** There is no implicit permit-all state, and
  no first-run convenience exception.
- The seeded demo is not an exception either: `make dev` allowlists exactly one
  host — the bundled `demo-target` container. The first-run experience works
  because the demo ships its own permitted system under test, not because the
  check is soft.
- Checked twice — at run creation and on the agent — so a DNS record repointed
  between admission and execution does not slip through.
- Loopback, link-local, and cloud metadata endpoints (`169.254.169.254`) are
  blocked from generator containers regardless of allowlist. So are the addresses
  that Alibaba Cloud, Azure, Google Cloud, and Oracle Cloud use besides that one,
  and all of them as a network without IPv4 reaches them (`64:ff9b::/96`). A
  permitted range that has one in it is open but for that address.
- **The network enforces it, for each run by itself** and before it starts
  ([ADR-0010](../adr/0010-the-network-decides-where-a-run-connects.md)). The two
  checks above say no early and in words. This is what holds when they are wrong.
- The policy version in force is snapshotted onto the run, so an audit can
  reconstruct what was permitted at the time.

Operators can widen the policy for a closed network. Disabling it on an
internet-reachable deployment turns the installation into an open attack proxy
and is not a supported configuration.

The policy rejects rather than warns, and warn-and-audit was considered and
rejected — see [ADR-0007](../adr/0007-target-policy-rejects-by-default.md).

### Less for a project

An administrator can give a project some of the organisation's targets, a number of
virtual users at once, and a longest test. The organisation has the same two ceilings
over everything together.

- **Less, never more.** A project's targets are what its list and the organisation's both
  permit, worked out when a run starts. Take one from the organisation and every project
  has lost it. The run's network is made from the result, as from any other list.
- **Users are counted over runs that have not ended**, under a lock, so two started
  together cannot both have the last of them. Lowering a ceiling stops nothing that runs.
- **Who is limited cannot lift it.** It takes `admin.system`, and the audit log has both
  figures.
- **A new project** can reach all that the organisation permits. Turn on "nothing until it
  is given targets" where that would be a way round the limits of another.
- **Stop every run** is one request, `POST /runs/cancel-all`. It stops what whoever asks may stop, and
  says how many go on.
- Users are not requests. A plan without pauses sends as many as it can.

## Plan static analysis

A `.jmx` can execute arbitrary code — JSR223 and BeanShell scripts, the OS
Process Sampler, JDBC samplers — with whatever privileges the generator holds.
Generator isolation is the enforcement boundary; static analysis is the layer
that lets humans and policy act *before* execution:

- `verify` names what reaches somewhere the plan does not say: scripts, databases,
  brokers, mail. The run's network limits decide where that is.
- An element Plimsoll does not know, a program to start, and another plan to load
  are **refused** by preflight and again by the generator, unless an administrator
  has permitted that element by name. Who permitted what is in the audit log.
  `plimsoll_contracts/elements.py` is the list.
- A plan that is **not written as JMeter writes one** is refused by both. JMeter's loader
  takes more than its saver writes, and then a plan can be one thing to it and another to
  whoever checks it. `not_as_saved` in `plimsoll_contracts/tree.py` says what that is.
- Analysis is defence-in-depth, not the boundary. A plan that passes it still
  runs as hostile input inside an isolated generator.

## Authentication

| Principal | Mechanism |
| --- | --- |
| Users | JWT access token (short-lived) + rotating refresh token |
| CI and automation | API keys, `plim_live_*` / `plim_test_*` |
| Generator agents | Short-lived, run-scoped token, single run, expires with it |
| Enterprise | OIDC, asked again after 12 hours or what was chosen; SAML and LDAP (v1.0) |

**Roles** are in the organisation (administrator, performance engineer, tester, viewer, and
guest, who holds nothing) and in a project (project administrator, engineer, tester, viewer).
In an open project the two add up. In a closed one only the role in the project counts, but
for the organisation's administrators. [Access to a project](08-project-access.md) has the
table.

Passwords use **Argon2id**. One that somebody else made is good for choosing another, and for
nothing else. API keys are stored as SHA-256 hashes and displayed
once; a leaked key is revoked, never recovered. Refresh tokens rotate on use, and
reuse of a consumed refresh token revokes the family — that is how token theft
is detected.

Agent tokens are the notable improvement over a host-registration model: there
is no long-lived shared secret sitting on a generator waiting to be stolen,
because generators do not outlive their run.

## Authorisation

Enforced server-side on every request. The frontend consults permissions only to
decide what to render — hiding a control is not access control.

```python
# API layer
authorize(principal, "test.execute", project_id=test.project_id)
```

Backed by row-level security in PostgreSQL ([data model](04-data-model.md)), so
a missing filter fails closed rather than leaking. Client-supplied
`organization_id` values are never trusted; the value comes from the
authenticated principal.

## Secrets

- Plans reference variables (`${DB_PASSWORD}`); they never contain credentials.
- One can be made for a project. It is then found from there and nowhere else, and before a
  shared one of the same name. An API key can be made for some projects in the same way
  ([access to a project](08-project-access.md)).
- Resolution happens at run start, injected into the generator **in memory** —
  not written to disk, not baked into an image, not passed on a command line
  where `ps` would show it and JMeter would log it. The engine reads them once,
  through a pipe.
- Storage is encrypted at rest with an external key: Vault, AWS Secrets Manager,
  Azure Key Vault, or Kubernetes Secrets depending on deployment.
- Results, logs and error messages are scrubbed of those values before they leave
  the generator: each is replaced by its name in brackets, as it was stored and as
  a URL would carry it. Not covered: a value under four characters, one the plan
  transforms (Basic authentication is one), and a transaction's *name*, which is
  shown as the plan gives it. The hosts under test are left readable.
- Secrets are never returned by the API, only referenced by ID.

## Generator isolation

```mermaid
flowchart LR
    subgraph CP["Control plane"]
        API["api"]
        WORKER["worker"]
        PG[("PostgreSQL")]
        REDIS[("Redis")]
    end
    STORE[("Object storage")]
    DNS["Resolver"]

    subgraph RUN["One run: untrusted"]
        GEN["generator<br/>any code a plan holds"]
    end
    OTHER["Another run's generators"]
    META["Cloud metadata"]
    REST["Everything else"]
    SUT["Permitted targets"]

    GEN -->|"run's own token"| API
    GEN -->|"signed link, one object"| STORE
    GEN --> DNS
    GEN ==> SUT
    WORKER -->|"makes, limits, removes"| RUN
    GEN x--x PG
    GEN x--x REDIS
    GEN x--x OTHER
    GEN x--x META
    GEN x--x REST
```

An arrow is let through and a cross is not, by a `NetworkPolicy` on Kubernetes and by the
guard's rules on Docker.

- Non-root user, no added capabilities. On Kubernetes the root filesystem is read-only and
  `/tmp` is all that can be written to; on Docker the container can write to what its user
  owns, so that what it wrote can be measured.
- CPU and memory limits per generator, so one run cannot starve another.
- A limit on what it writes (`PLIMSOLL_GENERATOR_DISK_LIMIT`, `generators.diskLimit` in the
  chart, 10 GB). The agent stops at nine tenths of it and says why. A plan's own code could
  end the agent, so the runtime holds it too: the kubelet ends the pod, and on Docker the
  worker looks every ten seconds and ends the container. Between two looks a fast writer
  can go past it, and a file that is deleted while it is open is not seen.
- Each run can connect to its organisation's permitted targets and the control
  plane, and not to another run's or its generators.
- Of the control plane it reaches one port, 8001, which answers generators on their own
  channel and nothing else. Where people sign in is another port, 8000: the API believes the
  proxy about the address of a request, and a plan that reached it could claim any. A cluster
  that ignores NetworkPolicy does not keep this apart either.
- No cloud metadata access — otherwise a malicious plan could exfiltrate the
  node's IAM role.
- Run-scoped credentials only. A compromised generator can affect its own run
  and nothing else.

## Transport and API hardening

TLS 1.2 or better everywhere, including agent traffic. Agents connect
**outbound only**, so no inbound path into the generator network is required.

Rate limiting per principal and per organisation · strict request validation via
Pydantic · CORS allowlist · security headers (HSTS, CSP, `X-Content-Type-Options`)
· CSRF protection on cookie-authenticated routes · parameterised SQL only,
never f-string interpolation · structured audit logging of every state change.

## Supply chain

Dependencies are pinned with hashes. On every change CI runs `pip-audit`, `npm audit`,
Trivy on the images, CodeQL on the source, Gitleaks on all of history and zizmor on
the workflows. Dependabot proposes updates weekly, a week after they came out, and
security fixes at once. Releases are signed and carry a signed list of what is in
them. [Tools](../tools.md) says what comes next.

## Deliberate non-goals for v0.1

Stated plainly so nobody assumes otherwise: no OIDC or SAML, no HSM-backed key
management, no per-field encryption beyond the credentials table, no FIPS mode.
These are [roadmap](../roadmap.md) items. The controls that *are* present from
v0.1 — target policy, RLS tenancy, Argon2id, hashed API keys, encrypted
credentials, audit logging — are the ones whose absence would be unsafe rather
than merely inconvenient.
