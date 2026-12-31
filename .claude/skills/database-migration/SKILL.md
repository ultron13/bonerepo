---
name: database-migration
description: "Write or review an Alembic migration, table, index, row-level-security policy, or database role for Plimsoll. Use whenever the schema changes or a query crosses organisations."
---

# Changing the schema

Migrations live in `apps/api/plimsoll_api/migrations/versions/`, numbered. Create one with `make revision m="what changed"`.

## Every tenant table

- `organization_id NOT NULL`, with `ENABLE` **and** `FORCE ROW LEVEL SECURITY`.
- A policy with both `USING` and `WITH CHECK`. Without the second, a tenant can write rows into another.
- Grants to `plimsoll_app`, no wider than the code needs. Audit and policy history are append-only: no `UPDATE`, no `DELETE`.
- A case in `test_tenant_isolation.py`.
- **What belongs to a project** has a `project_id` and the policy `reach`: restrictive, and asks `projects`. A table that knows only its test or run gets the column from the trigger `project_of_parent`. `test_project_reach.py` fails for a table that has no policy and no reason why not.
- **What narrows access stops the way back**, and says what to delete first: the version before would open it. A test that makes such a row removes it, or the restore drill cannot go back. During the upgrade the old code must refuse it, not widen it: `auth_api_key` hides a key for some projects.

## Three roles

- `plimsoll_owner` migrates. Nothing that serves traffic holds its URL.
- `plimsoll_app` is the API and the worker. It owns nothing, so policies always apply.
- `plimsoll_auth` cannot sign in. It owns the few `SECURITY DEFINER` functions that must look across organisations (`auth_*`, `maintenance_*`).

A new cross-tenant function: CREATE on the schema for `plimsoll_auth` only around `ALTER FUNCTION ... OWNER TO`, a grant to it and a `cross_organisation` policy on each table it touches, as in 0015 (never `BYPASSRLS`, never `USING (true)`: the owner is a member of that role); set `search_path`, revoke from `PUBLIC`, return the fewest columns possible, and say in a comment why one organisation is not enough.

## Rules

- Never edit a migration that has been on `main`. Add another. (0001, 0002 and 0011 were, once, for the reason in ADR-0008.)
- Write a real `downgrade`, and run up, down, up. The restore drill does this on a copy.
- Old code runs against the new schema during a deploy. Add first; remove in a later release.
- Plain PostgreSQL 15 or later: no extension, nothing that takes a superuser. That is what lets it run on any cloud (ADR-0008).
- A clearing function deletes a bounded batch, and the worker calls it until it returns 0.
- `migrations/env.py` takes an advisory lock and sets `lock_timeout`, so a blocked migration fails instead of queueing every request behind it. Do not remove either.
- A column that holds a secret goes in `TABLES` in `scripts/rotate-credential-key.py`, or the next rotation loses it.
- Timestamps are `TIMESTAMPTZ`.

## A policy that asks another table

- Two tables whose policies ask each other are refused as endless recursion, and so is every query on either. Give one of them the column it asks for.
- Ask with `x IN (SELECT id FROM small_table)`, which is worked out once for a query. Asked for each row, or against a table as long as `test_runs`, it took 100 to 180 ms where a column of its own took 5.
- `INSERT … RETURNING` needs the new row to be visible as well. A policy that depends on a second row refuses the first.
- A count for the whole organisation is wrong, and silent, as soon as a policy hides part of it.
- Try it before proposing it: `createdb -T` a copy, fill it, `EXPLAIN ANALYZE` as `plimsoll_app`, and drop it.
- A policy that is changed is written out whole. Take it from `pg_policies` on a database that is up to date, and not from the migration that first made it: a later one may have added to it. Compare the two again after `downgrade`.
- A `CHECK` lets a row through when it comes out as `NULL`. `role IN ('A', CASE WHEN … THEN 'B' END)` permits everything: write `OR` and `AND`. Try a value that has to be refused.
- A view gets `WITH (security_invoker = true)`, or it shows what its owner may see.
