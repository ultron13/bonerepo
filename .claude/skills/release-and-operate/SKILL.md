---
name: release-and-operate
description: "Work on Docker images, compose, GitHub Actions, the Helm chart, releases, backups, key rotation, or production incidents for Plimsoll."
---

# Shipping and operating

- `make dev` must work from a clean clone with only Docker and make. Breaking it blocks a release.
- CI runs the same make targets as people do. A gate only CI can run is one nobody can reproduce.
- Pin actions to a commit SHA with the version in a comment. Pin image tags; never `latest`. An upstream image can be withdrawn, so check that a tag still pulls.
- An image that CI steps run in needs `ps`, or a cancelled build cannot stop what it started.
- Images run as a non-root user, start the program directly, and hold no build tools or secrets.
- The chart creates no secrets and no database. The worker uses the API's image with another command. `infrastructure/kubernetes/README.md` says what is proven and what is not; keep it true.
- Generators reach the API at port 8001, which answers their own channel and nothing else (`GeneratorDoor`). Never open 8000 to them: what the proxy says about an address is believed there.
- A new thing every generator must reach is opened in the chart's NetworkPolicy, in the Docker guard's `control`, each on its own port, and added to `infrastructure/kubernetes/test/isolation.yaml`, along with what must stay blocked.
- The migration job alone holds the owner's database URL.
- Workers may be more than one since a run has one writer at a time. Up to 0.1.3 they may not: results were lost.
- The chart works with other tools and installs none. `docs/tools.md` says which.
- An alert says what to do in `docs/operations.md`, under its own name, and has a case in `infrastructure/prometheus/alerts.test.yaml`: one where it fires, one where it stays quiet. `make alerts-test`. A counter with labels is made at zero when the process starts, or its first event is not a rise.
- `make chart-test` installs the chart in a throwaway cluster and runs a load test through it. Run it, or let CI, before saying that a chart change works. Reading YAML is not a test.

## Any cloud

Plimsoll must run on whichever cloud its owner uses that day. So: plain PostgreSQL (ADR-0008), object storage only through `apps/api/plimsoll_api/storage/`, where every store does all that `Store` asks, the pod's identity before a key, and nothing in the chart that one provider alone has. `make storage-test` runs load tests against Azure's and Google's emulators. An emulator is not the cloud: say which of the two something was tried on.

## An install of somebody's own

- Everybody who clones this runs a copy of their own. Nothing may call home, need an account of ours, or assume our registry where a build of theirs will do (`--build`).
- `infrastructure/single-server/server.sh` is that for one machine, and `docs/install.md` is what people read. A new setting, volume or service goes into its compose file as well as the development one and the chart. `make server-test` installs, runs a load test through the proxy, loses the data and restores it, then goes from the last release to these files and back.
- Nothing there may work with a value from this repository. Compose says `:?` for each, and `settings.env` is made once and never again: a second install finds it.
- Only the proxy has a port. A download is signed for the public name, so the proxy passes the store's path with the host as it came.

## Releasing

`docs/releasing.md` is the procedure. What must stay true:

- `CHANGELOG.md` gains the version, its date, and what an operator must do, in the pull request that prepares it. Find that in the difference since the last tag of the chart, `config.py`, the agent and the migrations, not in the titles of pull requests: what stops a working install is rarely in one.
- Only a version tag on a commit that passed on `main` publishes. Pushing one is publishing: do it only when the owner asked for that release.
- The job that builds cannot publish, and the job that publishes builds nothing. It pushes the very image that was scanned.
- Every release waits for the owner's approval. Approving is theirs, or done only when they have asked for that release by name.
- A published version is never replaced, and there is no `latest`.
- A change to any of this, and a new version, is rehearsed by the pull request that makes it. Look for the Release checks there: a rehearsal that did not start is not one that passed.

## Data

- A script beside an installation runs against the version before, during an upgrade. Send in what it needs (`scripts/stream-objects.py`), and call nothing that is new in the image.
- `make backup` saves roles, database and objects. `make restore-drill` proves they restore, with row-level security intact. The credential key is **not** in the backup, and stored secrets are unreadable without it.
- Both ask for room before they write. `scripts/restore.sh` ends with 3 when it has changed nothing, and `infrastructure/single-server/server.sh` lets people in again only then. `scripts/stream-objects.py` and `scripts/restore-objects.py` are sent into the container, which can be of an older version.
- Rotate the credential key with `scripts/rotate-credential-key.py`: add the old key to the retired list, re-encrypt, then remove it. Any other order loses data.

## During an incident

1. Stop load first: cancel the runs. A generator hitting the wrong system is the worst case.
2. `/healthz` says a process is alive; `/readyz` says which dependency is not.
3. Stuck run: look at the worker's log for its run id, then the generators' `detail`.
4. Keep evidence. Audit logs are append-only; do not work around that.
5. Afterwards, add a test that would have caught it. See `docs/operations.md`.
