# ADR-0016 — Less load than was asked

**Status:** Accepted · **Date:** 2026-12-31

## Context

A run was judged by what it measured, and nobody asked how much that was. In an audit a run of
100 users for 120 seconds had 3 of them for 5 seconds, and passed. JMeter ends without an error
when its users are gone, and they go for ordinary reasons: a thread group that stops a user at an
error, a data file that ends, a set number of loops. Somebody may also press *Stop*.

It is worst with users who stop at an error. The more a service fails, the less it is asked, and
the better it looks.

A rate of new users was checked already ([ADR-0012](0012-load-as-a-rate.md)). A number of users
was not.

## Decision

**A run that had less load than it was asked for is `INCONCLUSIVE`, unless it broke a limit.**

- **Time.** The engine of a generator was gone more than 5% of the duration too soon, and more
  than five seconds.
- **Users.** From the end of the ramp-up on, a generator had fewer than 95% of the most that it
  ever had, or was more than 5% and more than two short of what it was given. For ten seconds,
  and for 5% of that time.

- **Time in which nothing came back.** Nothing was written in a window, and every request that
  was under way in it took more than three times what is usual for it. For ten seconds, and for
  5% of that time. A percentile counts answers and not minutes: a target that hangs for most of a
  run is in it as one slow answer for each user.
- **An end without results.** The engine was there, nobody waited, and there is no result: for
  as long, and for more than twice the longest pause before. The load was over, or what it
  brought could not be written.
- **A generator that never said what it had measured**, so that the run had to be ended without it.

A limit that broke under less load would have broken under all of it, so that stays `FAIL`. This is
where it differs from a generator that was short of processor, whose figures are not the target's.

It is said what was missing and what to look for. A run that somebody stopped says that instead.
Neither can become a baseline.

## Consequences

- A pipeline whose plan ends by itself, long before the duration, exits 4 and not 0. Its duration
  has to match, or its loop count be infinite. The advice about a plan said so before the run.
- Two users may be missing of each generator without a word, and never more than a fifth of what
  it was given. A plan that shares its users out between groups rounds. With fewer than five users
  for a generator, all of them have to come.
- A plan with two thread groups that each take all the users has twice as many, and one group can
  leave unnoticed.
- A generator from before this does not say how long its engine was there. Its last word stands
  for that, which comes a little later.
- Each generator counts from the first request of its own load. The users of a set-up or a
  tear-down group are none of the load, unless the group is called as one that is.
- A request that is always slow is not held up, and its percentile says what it takes. A target
  that hangs for some of the users while others are answered is not noticed here.
- Check runs and runs that were stopped because their target was down are left out.
