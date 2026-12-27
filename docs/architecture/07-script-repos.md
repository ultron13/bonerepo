# 7. Script repositories

The tester-owned half of the contract. [ADR-0002](../adr/0002-git-sourced-scripts.md)
decided that test plans come from Git; this document defines what a well-formed
script repository looks like, so "point Plimsoll at your repo" has a precise
meaning for the performance engineer who owns it.

A bare repository containing nothing but a `.jmx` works — existing JMeter
assets run unchanged, and that migration story stays true. The manifest
described here is what makes a repository *self-describing*: plugins pinned,
JMeter version declared, data files and variables explicit, verifiable before
the platform ever clones it.

New to this? Begin with [writing a plan](../writing-plans.md).

## Layout

Plimsoll imposes no repository structure — the plan path is configured per
script repo — but the template repository uses this shape and the documentation
assumes it:

```
your-service/
  perf/
    plimsoll.yaml        # manifest — see below
    checkout.jmx
    login.jmx
    data/
      users.csv
      cards.csv
```

Plans, data, and manifest live beside the code they exercise and version with
it. Everything a plan references resolves by **relative path** from the plan
file, because the agent clones the repository at the pinned SHA and runs from
that checkout.

## The manifest: `plimsoll.yaml`

Looked up in the plan's directory first, then upward to the repository root.
One manifest can describe many plans.

```yaml
version: 1
engine: jmeter

jmeter:
  version: "5.6.3"        # the version the plans are tested against

plugins:
  - id: jpgc-casutg       # Custom Thread Groups
    version: "2.10"
    sha256: "9f2c4a…"     # checksum of the plugin jar

plans:
  - path: checkout.jmx
    data:
      - path: data/users.csv
        distribution: unique     # shared | partitioned | unique
      - path: data/cards.csv     # distribution defaults to shared
    variables:            # names only — values come from Plimsoll secrets
      - API_BASE_URL
      - DB_PASSWORD
  - path: login.jmx
    variables:
      - API_BASE_URL
```

Rules:

- **`variables` are names, never values.** Values resolve from the platform's
  secret store at run start and are injected in memory
  ([security](05-security.md)). A manifest containing a credential fails
  verification.
- **A plan must bridge properties to variables itself.** Values arrive as
  JMeter *properties* (`-JAPI_HOST=...`), because the plan is never rewritten
  ([ADR-0006](../adr/0006-jmeter-first-executor.md)) and a property is the only
  thing that can be set from outside a `.jmx`. JMeter keeps properties and
  variables in separate namespaces, so `${API_HOST}` does **not** read a
  property of that name. Declare a User Defined Variables element that reads
  it:

  ```xml
  <Arguments guiclass="ArgumentsPanel" testclass="Arguments" testname="User Defined Variables">
    <collectionProp name="Arguments.arguments">
      <elementProp name="API_HOST" elementType="Argument">
        <stringProp name="Argument.name">API_HOST</stringProp>
        <stringProp name="Argument.value">${__P(API_HOST,)}</stringProp>
        <stringProp name="Argument.metadata">=</stringProp>
      </elementProp>
    </collectionProp>
  </Arguments>
  ```

  Without it the reference resolves to empty and the sampler fails at run time
  rather than at verification, which is the worst place to find out. The same
  applies to the workload: `num_threads` reads `${__P(threads,10)}`, and a
  thread group that hard-codes its count ignores the workload the operator
  configured. The demo plan in `images/script-fixture/repo/perf/checkout.jmx`
  is the worked example.
- **Plugins pin a version and a checksum.** An unpinned plugin is a
  supply-chain hole and an unreproducible run.
- **`distribution` defaults to `shared`.** [Data files](#data-files) says what
  each way promises and what it asks of the plan.
- **What Plimsoll does not know is refused**, here and at the start of every
  run: a misspelt setting, a distribution that does not exist, another engine.
  A setting that is read and not applied is worse than none.
- **The manifest is optional** for a repository that needs nothing beyond stock
  JMeter: `verify` parses the plan, discovers referenced data files, and the
  run uses the pool's default generator image. It becomes required the moment a
  plan needs a plugin outside the default image — at that point inference would
  be guessing, and guessing is how a plan works locally and fails at 5,000
  virtual users.

## A plan for a rate

For a test that asks for [new users at a rate](02-execution-plane.md#workload-model), the
plan has an Open Model Thread Group in place of a Thread Group. JMeter 5.5 and later has it,
under Add → Threads. Its *Schedule* is this and nothing else:

```
${__P(schedule)}
```

Plimsoll fills it in. On your own machine you do:

```bash
jmeter -n -t perf/checkout.jmx -Jschedule="rate(5/sec) random_arrivals(30 sec) pause(15 sec)"
```

Every arrival goes through the plan once. A timer in it makes a user stay longer and does
not change the rate. The test and the plan have to agree, or `WORKLOAD_WIRED` fails.

## Trying a plan

**Check the plan**, on a test's page, sends one user through it once and shows each request,
its answer, and what an assertion expected. See [a check run](02-execution-plane.md#a-check-run).
Do it after each change and before any load: a hundred users with a wrong password measure
how fast a service refuses.

## Data files

```yaml
    data:
      - path: data/users.csv
        distribution: unique
```

| Distribution | Who has which rows | Good for |
| --- | --- | --- |
| `shared` | Every generator has all of them. With three, a row may be sent three times at once | Products, search words |
| `partitioned` | Every generator has rows of its own, as many as the others or one more. Users of one generator take turns with them | Rows to be used up, orders to be paid once |
| `unique` | Every virtual user has rows of its own for the whole run, and nobody else ever has them | Accounts |

With `unique`, a file of 1,000 rows for 300 users gives each three or four, which that user
goes through again and again. For one account each, give as many rows as users.

**A test does not start when a promise cannot be kept.** The check `DATA_FILES` says why:

- fewer rows than users for `unique`, or than generators for `partitioned`
- the same row twice in a `unique` file: two users would share it
- the first line is the names of the columns and the plan reads it as data. Tick *Ignore
  first line* in the CSV Data Set
- neither *Recycle on EOF* nor *Stop thread on EOF* is ticked: after its last row a user
  would go on with `<EOF>` for a name. For a `shared` file this is said and not refused
- no CSV Data Set of the plan reads the file by that name, or two read it in different ways
- a function such as `${__CSVRead(…)}` reads it too, and would not keep to the shares
- `partitioned` with *Sharing mode: Current thread*, where every user begins at the top
- `unique` with a thread group that starts new users as it goes, such as the Open Model
  Thread Group
- the file is larger than 32 MiB, in UTF-16, or outside the plan's directory

Two rows are the same only when they are so to the letter. An account that is there twice
with two passwords is not noticed.

Rows are counted as JMeter counts them, with *Allow quoted data* and *Ignore first line* as
the plan has them. Empty lines are left out: JMeter takes one for the end of the file.

**In the plan** nothing changes. For `unique`, the generator runs a copy in which that CSV
Data Set reads `users.csv.users/${__threadNum}.csv` with the sharing mode *Current thread*,
which is JMeter's own way to do it. *Recycle on EOF* and *Stop thread on EOF* then count for
each user's own rows.

## Plugin and JMeter-version resolution

Generator images are published per supported JMeter version
(`ghcr.io/ultron13/generator:jmeter-5.6.3`), with the common `jpgc-*` set baked
in at pinned versions. Resolution order for a plugin named in the manifest:

1. Present in the generator image at the pinned version → use it.
2. Available from the organisation's configured plugin mirror, checksum
   verified → installed at provision time.
3. Otherwise → **verify fails**, reporting the plugin id, the version wanted,
   and which images and mirrors were checked.

**The agent never downloads plugins from the public internet at run time.**
That rule is what keeps air-gapped deployments possible and keeps a run's
execution environment reproducible from its `configuration_snapshot`. A
repository's `jmeter.version` selects the image; a pool declares which image
versions it can run.

## What `verify` checks

`POST /script-repos/{id}/verify` validates the repository against this
contract and reports every failure at once:

- Credential works, ref resolves to a commit, plan exists at that path
- Manifest parses and its schema `version` is supported
- Every declared data file exists at the ref; every file the plan references
  is declared or discoverable
- Files that are to be `partitioned` or `unique` can be. Whether there are rows
  enough is known when a test says how many users
- Every plugin resolves per the order above
- Declared variables cover the `${…}` references in the plan — names only;
  values are checked at run start, not here
- Risky elements are flagged (v0.2) — script samplers, process execution,
  JDBC, file access — and rejected where the organisation's element policy
  denies them ([security](05-security.md))
- The plan parses: thread groups, transaction controllers, and timers are
  reported back, which is how the workload editor knows what it is configuring

## GitHub integration

**The result of a run is shown on the commit it tested**, and so in its pull request. It is
off until a repository has a token for it: "Results in GitHub" on the project's page, or
`verdictCredentialId` in the API.

- The token is a `GIT_TOKEN` credential. A fine-grained one needs **Commit statuses: read
  and write** for that repository and nothing else. It is sent to that repository's host only.
- A run is `pending` while it goes on. Then it is `success` when it passed, with or without
  a warning, `failure` when it broke a limit, and `error` when it was cancelled, could not run
  or proved nothing.
- It is named `plimsoll/PROJECTKEY/Test name`. A branch rule can ask for that name. Renaming
  the test changes it.
- When a test ran twice at one commit, the later run counts. A
  [check run](02-execution-plane.md#a-check-run) says nothing.
- **Everybody who can read the repository sees** the test's name, the run's number and how it
  went. No figure and no limit is named. The link needs an account here.
- Which commit: the one the plan came from. That is the change itself when the plans live
  beside the code and the pipeline passes [`--ref`](../cli.md#testing-the-change-itself).
- What does not arrive is tried five times in half an hour. The project's page says why the
  last one did not.

GitHub Enterprise Server is asked at `/api/v3` on the repository's host. Other Git hosts are
not supported yet. [ADR-0013](../adr/0013-results-as-commit-statuses.md) has the reasons.

Planned: a **GitHub App**, for short-lived tokens in place of a long-lived one, and **push
events**, so that a merged plan appears here by itself.

## Advice about a plan

A plan can be valid and still measure less than it seems to. `verify`, `POST /tests/{id}/validate`
("Look for problems" on a test's page) and the start of a run say so. **None of it stops a
run**: a plan may have its reasons. What a run was told is kept in its snapshot, and shown
beside its results.

| Code | What it means |
| --- | --- |
| `ANSWERS_SAVED` | A listener writes every answer to a file, which slows the generator down |
| `RESULTS_WRITTEN_TWICE` | A listener writes a results file of its own, which is lost |
| `NO_PAUSE` | Users ask again the moment they are answered. Not said of users that arrive at a rate |
| `ENDS_EARLY` | Users leave after a set number of times through the plan, so the load falls away |
| `PAUSE_COUNTED` | A transaction counts its users' pauses as time they waited, as JMeter does unless a plan says not to |
| `NAME_VARIES` | A request's name has a changing value in it, so each request is its own transaction |
| `NAME_SHARED` | Different requests have one name, and are reported as one |
| `NO_ASSERTION` | Nothing looks at the answers, so an error page with status 200 is a success |
| `NO_TIMEOUT` | A request may wait for ever, and one that does is in no result |

A result viewer without a file name does nothing in a run without a screen, so nothing is
said of it. The rules are in `plimsoll_contracts/lint.py`. They read the plan and send nothing.
They cannot know what the application should say, or what a script does.

## Tooling

- **Template repository** — `ultron13/jmx-template` is the layout above with a
  working plan against the bundled demo target. `plimsoll init` scaffolds the
  same thing into an existing repository.
- **`plimsoll plan lint`** — planned: the `verify` checks and the
  [advice about a plan](#advice-about-a-plan) without a server, runnable as a pre-commit hook or CI step in the script
  repository itself, so a broken plan never merges. Packaged as a GitHub
  Action, so the check runs on every pull request to the script repository.

Large datasets remain follow-on work: Git LFS support and object-storage
references for files too big to clone per generator. Until then, keep CSV
files small enough that cloning them per generator is unremarkable.
