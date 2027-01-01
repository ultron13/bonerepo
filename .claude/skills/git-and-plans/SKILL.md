---
name: git-and-plans
description: "Change how Plimsoll reads script repositories, resolves Git refs, parses JMeter .jmx plans or plimsoll.yaml manifests, builds bundles, or validates a test before it runs."
---

# Repositories and plans

- `git/client.py` fetches; `plimsoll_contracts/jmx.py` parses; `plans/manifest.py` reads `plimsoll.yaml`; `services/preflight.py` decides whether a test can run.
- There is **one** plan parser. Preflight and the agent must read a plan the same way, or a run passes the check and does something else.

## Git

- Match refs exactly: `main` must not resolve to `aaa/main`. Annotated tags peel to their commit.
- The remote is hostile. Resolve and check the address, pin it, and bound time and size. `PLIMSOLL_GIT_ALLOWED_HOSTS` is how a private server is permitted.
- Places are few (`_Places` in `git/client.py`) and shared fairly between organisations, by `GitAccess.owner`. Whatever builds a `GitAccess` for an organisation says whose it is.
- Over ssh a host is known by its key, kept with the credential (`host_keys`). The first use remembers it, through `GitAccess.remember`; every later one is strict. The name is who, the address is where: both are given to ssh. `apps/api/tests/unit/test_git_ssh.py` has a real server that changes its key.
- What goes into `GIT_SSH_COMMAND` is read by a shell. Build it with `shlex.join`.
- No credentials in a URL, an error, or a process list.
- `git/github.py` tells a commit how its run went, and `apps/worker/plimsoll_worker/verdicts.py` sends it. What is to be said is a row in `run_verdicts`, made with the run. No figure, limit or target goes in it: a public repository shows it to everybody. `failure` is only for a broken limit; whatever proved nothing is `error`. The script fixture plays GitHub: `/statuses` has what it was told.
- A run pins a commit SHA. A branch moving afterwards changes nothing.

## Plans

- **JMeter goes by the tag; `testclass` is only a note.** Ask `class_of` in `plimsoll_contracts/tree.py`, never the attribute. `not_as_saved` there refuses what JMeter would load and never write, so nobody has to follow its loader. Loosen it only with a plan that JMeter itself saved, and run all `.jmx` files of JMeter's source through it: all 101 of 5.6.3 pass.
- Disabled is not the same as does not run: a Module Controller switches on the element that it names, whatever is off around it (`_brought_in`). What is off inside that one stays off. The fixture's branch `module` is run by JMeter itself.
- Handle: disabled elements and their children, variables from user-defined variables, CSV files and extractors, `${__P(name,default)}`, a full URL in the path field, HTTP defaults, and proxies.
- `WORKLOAD_WIRED` fails a plan whose thread group ignores the workload, because it would run its own user count while the report claims the requested one.
- A test with `arrivals` needs a plan that `takes_schedule`: an Open Model Thread Group that reads `${__P(schedule)}`. A test without them must not have one. Each mismatch would run, and send something else.
- **Data files** are shared out by `plimsoll_contracts/data.py`, which preflight and the agent both use. It counts rows as JMeter's `FileServer` and `CSVSaveService` do; look there before changing it. A promise that cannot be kept is refused before the run, never made smaller.
- The manifest is strict: an unknown word is an error. A new setting is applied or refused in the same change that reads it.
- A run that needs something of its generators asks for it in `Register.supports`. An older image is refused, because it would do without and say nothing.
- Preflight runs every check and returns every finding, never just the first.
- **Advice** (`plimsoll_contracts/lint.py`) is for a plan that runs and measures badly. It never fails anything; what must be refused is a check. Look in JMeter's source before adding a rule: a viewer without a file, for one, does nothing in our runs. Name the element, say what to do, and add the plan that is *right* to `packages/contracts/python/tests/test_lint.py` too, because a false alarm teaches people to skip them all. The fixture's `main` has no advice, and its branch `careless` has most of it.
- Parse XML safely, and limit its size.

A parser change needs a real plan fixture in the tests, not only a fragment.
- Elements are matched by JMeter's saved name, short or full (`element_name`). The lists in `elements.py` come from its `saveservice.properties`; go through them again with each JMeter version.
- `examples/plans/` is what people copy, and `docs/writing-plans.md` tells them how. Each plan there has no advice and is run by JMeter in `apps/api/tests/integration/test_example_plans.py`. A new rule in `lint.py` holds for them too; a new plan needs its line in the guide.
- JMeter takes a setting that is missing for its default, and the default can be the wrong one: a Transaction Controller counts pauses unless the plan says `includeTimers` is false. Look in its `*Schema.kt`.
