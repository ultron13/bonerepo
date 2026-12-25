# ADR-0008 — Any PostgreSQL will do

**Status:** Accepted · **Date:** 2026-12-25 · **Supersedes** the TimescaleDB part
of [ADR-0005](0005-redis-streams-over-rabbitmq.md)

## Context

Plimsoll should run on whichever cloud its owner is using. Two things about its
database prevented that:

- **TimescaleDB**, for one table and one retention policy. Azure offers the
  edition without retention policies, Google Cloud SQL does not list it, and
  neither does Amazon RDS for its newest versions.
- **A role with `BYPASSRLS`**, which owned the lookups that run before anybody's
  organisation is known. Creating one takes rights some services do not give.

What TimescaleDB gave in return was little. Compression is refused on a table
with row-level security, which is not negotiable here. The continuous aggregates
in the specification were never built. Every read is by run, which an ordinary
index serves. That left dropping old chunks.

## Decision

- `performance_metrics` is an ordinary table, everywhere. One schema, not one for
  each kind of server.
- The worker clears expired windows every hour, ten thousand rows to a
  transaction, through `maintenance_purge_metrics()`. How long they are kept is
  the function `metrics_retention()`, which only the schema's owner can replace.
- `plimsoll_auth` is an ordinary role. A policy on each table its functions use
  lets it through, and only while it is `current_user`, which is only ever inside
  one of those functions. The schema's owner is a member of the role and is still
  refused.

**Rejected: TimescaleDB where it exists.** Two schemas, two retention
mechanisms, and moving between clouds would mean converting between them.

**Rejected: native partitioning.** Dropping a partition is cheaper than deleting
its rows, but somebody has to create the next one in time, and a missing one is
lost metrics. The unique key would still work, so this stays open if a
deployment outgrows deletes.

**An exception to a rule.** Migrations that have been on `main` are not edited.
0001, 0002 and 0011 were, because a new database would otherwise have to install
an extension in order to remove it. A database that already ran them is brought
to the same schema by 0015, and `test_leaving_timescale.py` does that to one.

## Consequences

- PostgreSQL 15 or later, and an administrator who may create roles. No
  extension and no superuser. `make chart-test` installs with exactly that.
- Upgrading copies the metrics under a lock, once. It needs room for a second
  copy of the table, and runs should be finished first.
- Deleting leaves space for autovacuum to reclaim, where dropping a chunk gave it
  straight back. A very busy deployment may have to tune it.
- Not proven on any provider's own service: that takes an account with each.
