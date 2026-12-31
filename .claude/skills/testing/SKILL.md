---
name: testing
description: "Choose, write, run or debug Plimsoll tests: unit, integration, Playwright, or a full run with real JMeter. Use when a test fails, is flaky, or Docker is unavailable."
---

# Testing

| Suite | Command | Needs |
| --- | --- | --- |
| Unit | `make test` | nothing |
| Integration | `make test-int` | `make dev` running |
| Browser | `make e2e` | `make dev` running |
| Static | `make lint`, `make typecheck` | nothing |

Behaviour changes and their tests go in the same commit.

- Put pure logic where a unit test can reach it: verdicts, parsing, allocation, target matching.
- Use integration tests for what only a real service shows: row-level security, locks, stream redelivery, containers.
- Build a made-up record with the code that makes the real one (`WorkloadSpec(...).model_dump()`), not by hand. A test and the code that share a wrong field name agree with each other.
- Watch a new test fail first. When fixing a bug, reproduce it before touching the code.
- Test the refusal as well as the success.
- Wait for a condition, never for a fixed time.
- Write a plan for the script fixture as JMeter itself saves it. JMeter refuses an element without a `guiclass`, and a stand-in engine does not. `asserting` has an assertion that fails, `arrivals` a page that stalls.
- Do not assume a clean database: create your own project with a unique key.

## When a test fails

Decide which of the two is wrong, the code or the expectation, and say so. Do not skip, loosen or retry a test to get a green build. If the behaviour changed on purpose, change the test in that commit and explain it.

## Without Docker

Unit tests and static checks need only `uv sync` and `npm ci`. Postgres, Redis and an S3 stand-in can run natively for most integration tests. `test_leaving_timescale.py` alone needs a server with TimescaleDB, and starts one with Docker. Anything about containers, real JMeter or image contents is **not verified** until CI has run it, and a report should say so.

A browser test that fails once in CI leaves a screenshot and a trace: download `browser-tests` from the run, then `npx playwright show-trace trace.zip`. Look before you run it again. A failure that goes away by itself was still seen by somebody.
- A check in a shell script is tried both ways: with the rule, and with the rule taken out. Under `pipefail`, a command that is meant to refuse fails its whole pipe, so keep its words first and look at them after.
- Somebody who is invited has to choose a password before anything opens. `sign_in` in `apps/api/tests/integration/conftest.py` and `own` in `apps/web/e2e/password.ts` do that for tests about something else.
- `apps/api/tests/providers.py` has Entra ID, Okta and Google as their documentation describes them, each under its own host name, and `apps/api/tests/integration/test_sso_providers.py` signs in with each. When a real one behaves otherwise, change the stand-in first and see the test fail.
- An API that runs in the test's own process gets the settings of production and not yours: try such a test with `env -i PATH=$PATH HOME=$HOME`.
