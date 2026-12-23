"""Append-only audit, unambiguous sign-in, host-bound credentials, run recovery.

Revision ID: 0014_hardening
Revises: 0013_slug_lookup
"""

from __future__ import annotations

from alembic import op

revision = "0014_hardening"
down_revision = "0013_slug_lookup"
branch_labels = None
depends_on = None

# A trail the application can rewrite proves nothing, and a policy version is
# what a historical run is audited against.
APPEND_ONLY = ["audit_logs", "target_policies"]

DEFINER_FUNCTIONS = [
    "auth_lookup_user(text)",
    "auth_org_for_refresh(text)",
    "auth_api_key(text)",
    "auth_touch_api_key(text)",
    "auth_lookup_identity_provider(text)",
    "auth_slug_taken(text)",
    "maintenance_purge_dead_sessions()",
]

MAINTENANCE_FUNCTIONS = ["maintenance_unfinished_runs()", "maintenance_purge_receipts()"]
ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"

# Columns that are filtered on or cascaded through, and had no index.
INDEXES = [
    ("ix_plans_test", "performance_test_plans", "performance_test_id"),
    ("ix_sla_rules_test", "sla_rules", "performance_test_id"),
    ("ix_tests_project", "performance_tests", "project_id, created_at DESC, id DESC"),
    ("ix_script_repos_project", "script_repos", "project_id, created_at DESC, id DESC"),
    ("ix_script_repos_credential", "script_repos", "credential_id"),
    ("ix_refresh_families_hash", "refresh_token_families", "current_hash"),
    ("ix_refresh_history_family", "refresh_token_history", "family_id"),
    ("ix_run_generators_pool", "run_generators", "pool_id"),
    ("ix_runs_test", "test_runs", "performance_test_id"),
]


def upgrade() -> None:
    for table in APPEND_ONLY:
        op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM plimsoll_app")

    op.execute("ALTER TABLE credentials ADD COLUMN allowed_host VARCHAR(255)")

    # Sign-in finds a person by address alone, so an address must name one
    # person. FORCE binds the owner to its own policy, which would hide every
    # row from this update, so it is lifted for the statement and put back.
    op.execute("ALTER TABLE users NO FORCE ROW LEVEL SECURITY")
    op.execute("UPDATE users SET email = lower(email) WHERE email <> lower(email)")
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))")

    # pg_temp is searched first unless it is named, which would let a temporary
    # table stand in for `users` inside a privileged function.
    for function in DEFINER_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function} SET search_path = pg_catalog, public, pg_temp")

    for index, table, columns in INDEXES:
        op.execute(f"CREATE INDEX {index} ON {table} ({columns})")

    # When the run entered its present status. A run that has been starting, or
    # stopping, for too long is stuck, and only this says for how long.
    op.execute(
        "ALTER TABLE test_runs ADD COLUMN status_changed_at TIMESTAMPTZ NOT NULL DEFAULT now()"
    )
    # Why a generator failed, in the agent's words.
    op.execute("ALTER TABLE run_generators ADD COLUMN detail TEXT")

    # Delivery is at least once and a merge adds, so a repeated message would
    # count its samples twice. One row per message already merged, written in
    # the transaction that merged it.
    op.execute(
        """
        CREATE TABLE metric_receipts (
            receipt          VARCHAR(255) PRIMARY KEY,
            organization_id  UUID NOT NULL,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_metric_receipts_created ON metric_receipts (created_at)")
    op.execute("ALTER TABLE metric_receipts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE metric_receipts FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON metric_receipts "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute(
        """
        CREATE FUNCTION maintenance_purge_receipts()
        RETURNS bigint
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH gone AS (
                DELETE FROM metric_receipts
                WHERE created_at < now() - INTERVAL '2 days' RETURNING 1
            ), stale AS (
                DELETE FROM idempotency_keys WHERE expires_at < now() RETURNING 1
            )
            SELECT (SELECT count(*) FROM gone) + (SELECT count(*) FROM stale)
        $$
        """
    )

    # A run lives in PostgreSQL and is announced on Redis. When the two part
    # company -- a crash between commit and publish, a broker that lost its
    # data -- nothing would look at the run again, while its generators went
    # on. This lets the worker ask what is unfinished. It returns two
    # identifiers and nothing else.
    op.execute(
        """
        CREATE FUNCTION maintenance_unfinished_runs()
        RETURNS TABLE (run_id uuid, organization_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp STABLE AS $$
            SELECT id, organization_id FROM test_runs
            WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
              AND created_at < now() - INTERVAL '30 seconds'
        $$
        """
    )
    op.execute("GRANT SELECT ON test_runs TO plimsoll_auth")
    op.execute("GRANT SELECT, DELETE ON metric_receipts, idempotency_keys TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    for function in MAINTENANCE_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function} OWNER TO plimsoll_auth")
        op.execute(f"REVOKE EXECUTE ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO plimsoll_app")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")


def downgrade() -> None:
    for function in MAINTENANCE_FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute("REVOKE SELECT ON test_runs FROM plimsoll_auth")
    op.execute("REVOKE SELECT, DELETE ON idempotency_keys FROM plimsoll_auth")
    op.execute("DROP TABLE metric_receipts")
    op.execute("ALTER TABLE run_generators DROP COLUMN detail")
    op.execute("ALTER TABLE test_runs DROP COLUMN status_changed_at")
    for index, _, _ in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {index}")
    for function in DEFINER_FUNCTIONS:
        op.execute(f"ALTER FUNCTION {function} SET search_path = public")
    op.execute("DROP INDEX IF EXISTS uq_users_email_lower")
    op.execute("ALTER TABLE credentials DROP COLUMN allowed_host")
    for table in APPEND_ONLY:
        op.execute(f"GRANT UPDATE, DELETE ON {table} TO plimsoll_app")
