# Load tests from Jenkins

Copy these into the GitHub repository that holds your `.jmx` files. Both run JMeter
without its window, in containers, each time the code changes.

| | `Jenkinsfile` | `Jenkinsfile.jmeter` |
| --- | --- | --- |
| Runs JMeter | through Plimsoll, on as many generators as the test needs | by itself, in one container on the build agent |
| Passes or fails on | the test's limits in Plimsoll | an error rate and a 95th percentile set in the file |
| Checks what it may load | yes, the target policy | no: limit the agent's network instead |
| Results | in Plimsoll, and Jenkins' test report | JMeter's own report, kept with the build |
| Needs | a Plimsoll server and an API key | nothing else |

The same plan does for both. Put it at `perf/checkout.jmx`, and have it read
`${__P(threads)}`, `${__P(rampup)}`, `${__P(duration)}` and `${__P(API_HOST)}`.

## Setting up Jenkins

1. Install the plugins: Pipeline, Docker Pipeline, GitHub Branch Source, JUnit, and
   HTML Publisher for the second file. Keep them up to date: GitHub Branch Source
   before `1989.v8b_98b_d4859b_7` let some forks change the pipeline
   ([advisory](https://www.jenkins.io/security/advisory/2026-12-09/)).
2. Have an agent that can run Docker. Whoever can use its Docker socket is root on
   it, so give it nothing else to do.
3. Add the credential named at the top of the file you chose, as "Secret text".
4. Create a **Multibranch Pipeline** with a GitHub source, signed in as a GitHub App.
   Under "Script Path", name `Jenkinsfile` or `Jenkinsfile.jmeter`.
5. Remove "Discover pull requests from forks". A plan and a Dockerfile are programs,
   and a stranger's would run on your agent with your credentials.
6. For pull requests from your own branches, choose "The current pull request
   revision". The other choice builds a merge that exists only inside Jenkins, which
   Plimsoll cannot fetch.
7. Tick "Periodically if not otherwise run". If GitHub can reach your Jenkins, add
   the webhook `https://<jenkins>/github-webhook/` too, and builds start at once. If
   it cannot, the periodic scan finds changes by itself.

For the first file, also:

- Put in your own address and test name.
- In Plimsoll, turn on "Let a pipeline choose the commit" on the test's page, and
  create an API key with the "Run tests" access.

## Good to know

- JMeter's report needs scripts, which Jenkins blocks in the pages it serves. Give
  Jenkins a
  [resource root URL](https://www.jenkins.io/doc/book/security/configuring-content-security-policy/),
  or download `results/report` and open it.
- JMeter exits 0 even when every request failed. `ci/jmeter/load-test.sh` is what
  turns the result into a pass or a fail.
- A secret goes in `SECRETS`, not in a `-J`: JMeter writes those to its log.

## Trying it first

In a clone of Plimsoll, with only Docker, make and [uv](https://docs.astral.sh/uv/):

```bash
make dev
make jenkins        # http://localhost:8090, and it prints the password
make jenkins-down
```

It builds both files as they are here, from a repository of its own, with only the
addresses and sizes changed. CI does the same and checks a pass, a failure, a push
and a cancelled build.
