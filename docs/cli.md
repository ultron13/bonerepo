# Load tests in a pipeline

`plimsoll test run --wait` starts a test, waits for it, and exits with the
result.

```bash
export PLIMSOLL_URL=https://plimsoll.example.com
export PLIMSOLL_API_KEY=plim_live_...   # from your CI system's secrets

plimsoll test run "SHOP/Checkout" --wait --timeout 30 --junit results/plimsoll.xml
```

The test is named as `PROJECTKEY/Test name`, or by its id.

## Testing the change itself

Without `--ref`, the plan comes from the branch the test names. A pull request
that changes the plan would then be judged by the plan it is replacing.

```bash
plimsoll test run "SHOP/Checkout" --ref "$GIT_COMMIT" --wait
```

The full commit is best: a branch may move while the build waits. Two things to
know:

- **The test has to allow it**: "Let a pipeline choose the commit", on its page.
  It is off by default. A plan can read the stored variables it names, so whoever
  may run any commit may read them. Do not build pull requests from strangers.
- **It chooses the plan, not the service.** Deploy the change first.

A control plane older than 0.1.3 does not know `--ref`. The command notices,
cancels the run, and exits 3.

## Trying the plan first

```bash
plimsoll test run "SHOP/Checkout" --check --wait && plimsoll test run "SHOP/Checkout" --wait
```

`--check` is no load test. One user goes through the plan once, and the command prints what
failed: the request, the assertion and what it expected. It exits 0 when nothing failed and
1 when something did. A control plane older than this refuses it. The build log can hold
part of what the service answered, in the words of an assertion;
[what is left out](architecture/02-execution-plane.md#a-check-run) says which secrets are not.

## Advice

Lines that begin with `advice:` say [what the plan measures badly](architecture/07-script-repos.md#advice-about-a-plan),
such as users that never pause. They are printed when the run starts, and never change the
exit code.

## Exit codes

| Code | Meaning | Who should look |
| --- | --- | --- |
| 0 | Passed. Broken *warning* limits are listed, and do not fail the build | Nobody |
| 1 | A limit was broken, the run was worse than its [baseline](architecture/03-metrics-pipeline.md#baselines-and-comparison), or the run was stopped early because the service kept failing | Whoever made the release |
| 2 | The command was used wrongly | Whoever wrote the pipeline |
| 3 | The test could not run: refused before it started, or failed on the way | Whoever owns the test |
| 4 | Inconclusive: it ran, or may have, and proved nothing. Generators were lost or were [short of processor](adr/0011-when-the-generator-was-the-limit.md), there was [less load than asked](adr/0016-less-load-than-was-asked.md), a limit had no data, it was cancelled, or the wait ran out | Whoever owns the test |

They are separate because a slow release and a broken test need different people.
Limits are held against what was measured [once all users were running](architecture/03-metrics-pipeline.md#the-steady-part-of-a-run),
and not against the ramp-up.

A test **with no limits passes** whenever it completes with the load it was asked for, and the
output says so.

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

A key for one team's pipeline needs one team's projects. Choose them under "Reaches", or add
`"projectIds":["..."]`. It then sees, starts and stops nothing else. Without that it reaches
every project of the organisation.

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

Or as a container, from 0.1.3: `ghcr.io/ultron13/plimsoll-cli:<version>`.

## Jenkins

[`examples/jenkins`](../examples/jenkins/README.md) has a `Jenkinsfile` that runs
the test through Plimsoll, one that runs JMeter by itself, and how to connect
Jenkins to GitHub. `make jenkins` starts a Jenkins with both already set up.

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

For a pull request, add `--ref "${{ github.event.pull_request.head.sha }}"`.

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
  That needs a few seconds: a CI system that kills a step at once, with no
  warning, gives no chance to.
- **Plimsoll restarts mid-run.** The run carries on, and the command waits up to
  five minutes for the control plane to come back.
- **The same step runs twice.** With the same `--idempotency-key` the second gets
  the first one's run, and its result, even if that run was cancelled. Name the
  attempt in the key when a retry should test again.
- **The pipeline should not hold a machine while it waits.** Leave out `--wait`,
  keep the run id it prints, and use `plimsoll run wait <run>` later. That only
  watches: giving up or being cancelled leaves the run as it is.
