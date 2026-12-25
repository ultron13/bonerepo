# Load tests in a pipeline

`plimsoll test run --wait` starts a test, waits for it, and exits with the
result.

```bash
export PLIMSOLL_URL=https://plimsoll.example.com
export PLIMSOLL_API_KEY=plim_live_...   # from your CI system's secrets

plimsoll test run "SHOP/Checkout" --wait --timeout 30 --junit results/plimsoll.xml
```

The test is named as `PROJECTKEY/Test name`, or by its id.

## Exit codes

| Code | Meaning | Who should look |
| --- | --- | --- |
| 0 | Passed. Broken *warning* limits are listed, and do not fail the build | Nobody |
| 1 | A limit was broken, or the run was stopped early because the service kept failing | Whoever made the release |
| 2 | The command was used wrongly | Whoever wrote the pipeline |
| 3 | The test could not run: refused before it started, or failed on the way | Whoever owns the test |
| 4 | Inconclusive: it ran, or may have, and proved nothing. Generators were lost, a limit had no data, it was cancelled, or the wait ran out | Whoever owns the test |

They are separate because a slow release and a broken test need different people.
A test **with no limits passes** whenever it completes, and the output says so,
unless it was stopped early.

A cancelled build exits with 128 plus the signal, as a shell command does.

## An API key

An administrator creates one in the web interface, under **API keys**. The "Run
tests" access is what a pipeline needs: it can start tests, but not change what
they accept. The same over the API:

```bash
curl -sX POST "$PLIMSOLL_URL/api/v1/api-keys" \
  -H "authorization: Bearer $TOKEN" -H 'content-type: application/json' \
  -d '{"name":"shop pipeline","scopes":["project.read","test.read","test.execute"],"expiresInDays":365}'
```

Either way the key is shown once. The command reads it from
`PLIMSOLL_API_KEY` only, because arguments are visible to other processes and end
up in logs. It refuses to send it over plain http to another machine unless told
`--insecure-http`. For a private certificate authority, set `SSL_CERT_FILE`.

**Before a key expires**, the command says so in the build log, without changing
the result, and the API keys page marks it. That is in its last 30 days, or the
last third of a shorter life. To replace one, create a new key, store it in place
of the old one, then revoke the old one. A control plane at 0.1.1 or older cannot
say, so there is no warning.

## Installing it

It needs Python 3.12 and is not on PyPI. With [uv](https://docs.astral.sh/uv/),
and no install step:

```bash
uvx --from "git+https://github.com/ultron13/bonerepo@<commit>#subdirectory=packages/cli" \
  plimsoll --help
```

Put a full commit SHA in place of `<commit>`, so that what runs beside your
secrets changes only when you change it. The command first came with release
0.1.1.

## GitHub Actions

```yaml
- uses: astral-sh/setup-uv@<commit>
- name: Load test
  env:
    PLIMSOLL_URL: https://plimsoll.example.com
    PLIMSOLL_API_KEY: ${{ secrets.PLIMSOLL_API_KEY }}
  run: |
    uvx --from "git+https://github.com/ultron13/bonerepo@<commit>#subdirectory=packages/cli" \
      plimsoll test run "SHOP/Checkout" --wait --timeout 30 --junit plimsoll.xml \
      --idempotency-key "$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT-checkout"
```

## GitLab CI

```yaml
load-test:
  image: ghcr.io/astral-sh/uv:python3.12-bookworm
  script:
    - uvx --from "git+https://github.com/ultron13/bonerepo@<commit>#subdirectory=packages/cli"
      plimsoll test run "SHOP/Checkout" --wait --timeout 30 --junit plimsoll.xml
      --idempotency-key "$CI_JOB_ID"
  artifacts:
    when: always
    reports:
      junit: plimsoll.xml
```

## When things go wrong

- **The build is cancelled, or the wait runs out.** The run is cancelled too, so no
  traffic is left with nobody watching. If it could not be, the output says so.
- **Plimsoll restarts mid-run.** The run carries on, and the command waits up to
  five minutes for the control plane to come back.
- **The same step runs twice.** With the same `--idempotency-key` the second gets
  the first one's run, and its result, even if that run was cancelled. Name the
  attempt in the key when a retry should test again.
- **The pipeline should not hold a machine while it waits.** Leave out `--wait`,
  keep the run id it prints, and use `plimsoll run wait <run>` later. That only
  watches: giving up or being cancelled leaves the run as it is.
