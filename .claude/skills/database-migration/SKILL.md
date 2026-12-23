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

## Three roles

- `plimsoll_owner` migrates. Nothing that serves traffic holds its URL.
- `plimsoll_app` is the API and the worker. It owns nothing, so policies always apply.
- `plimsoll_auth` cannot sign in. It owns the few `SECURITY DEFINER` functions that must look across organisations (`auth_*`, `maintenance_*`).

A new cross-tenant function: set `search_path`, revoke from `PUBLIC`, return the fewest columns possible, and say in a comment why one organisation is not enough.

## Rules

- Never edit a migration that has been on `main`. Add another.
- Write a real `downgrade`, and run up, down, up. The restore drill does this on a copy.
- Old code runs against the new schema during a deploy. Add first; remove in a later release.
- `performance_metrics` is a hypertable: a unique index must include the time column.
- `migrations/env.py` takes an advisory lock and sets `lock_timeout`, so a blocked migration fails instead of queueing every request behind it. Do not remove either.
- Timestamps are `TIMESTAMPTZ`.
