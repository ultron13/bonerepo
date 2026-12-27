# ADR-0013 — Results as commit statuses

**Status:** Proposed · **Date:** 2026-12-27

## Context

A developer looks at the pull request, not at Plimsoll. A pipeline that waits for a run
already shows the result there, as its own. A run that a schedule or a person started shows
nothing, although it tested a commit just as much.

GitHub has two ways to put a result on a commit. A **check run** can hold a report of its own.
Only a registered GitHub App may write one. A **commit status** is a state, a line of text
and a link. Any token that may write commit statuses can write one. A branch rule can ask for
either.

## Decision

**A commit status, with a token.** Every installation of Plimsoll is somebody's own. Each
would need to register an App, keep its private key and exchange it for tokens each hour,
before it showed the first result. The report is one click away, in Plimsoll, where who may
read it is decided.

- **A token of its own.** The repository names the token to report with. It can be the one
  that reads the plans, and it is better if it is not: reading needs no right to write.
- **It says that a run passed, broke a limit or proved nothing.** No figure and no limit's
  name: everybody who can read the repository reads it, and that may be everybody.
- **`failure` is only for a broken limit.** A run that was cancelled, could not run or
  proved nothing is an `error`. It keeps a build from going green, and does not blame the
  change.
- **What is to be said is a row in the database**, written with the run. A worker that
  dies costs time, and no pull request waits for ever.
- **The last run of a test has the word** on a commit, whichever of them ends last.

## Consequences

- Only GitHub, and GitHub Enterprise Server at `/api/v3`. The second has been tried only
  against a stand-in. Another Git host needs its own few lines in `git/github.py`'s place.
- A token runs out, and an App's key does not. The page of the project says why the last
  result did not arrive.
- An App is still the better way for many repositories. It can take the token's place
  later: nothing else here would change.
