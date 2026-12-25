"""Tests that run by themselves.

`next_run_at` is when, and nothing else decides it. A run remembers the schedule and
the moment it was for, and the two together are unique: however many workers see that
one is due, and however often, there is one run of it.

Revision ID: 0022_schedules
Revises: 0021_limits
"""

from __future__ import annotations

from alembic import op

revision = "0022_schedules"
down_revision = "0021_limits"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE schedules (
            id                   UUID PRIMARY KEY,
            organization_id      UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
            performance_test_id  UUID NOT NULL REFERENCES performance_tests (id) ON DELETE CASCADE,
            cron                 VARCHAR(100),
            run_at               TIMESTAMPTZ,
            timezone             VARCHAR(64) NOT NULL,
            enabled              BOOLEAN NOT NULL DEFAULT TRUE,
            runs_as              UUID NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            next_run_at          TIMESTAMPTZ,
            not_before           TIMESTAMPTZ,
            last_run_id          UUID REFERENCES test_runs (id) ON DELETE SET NULL,
            last_error           TEXT,
            last_error_at        TIMESTAMPTZ,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            CHECK ((cron IS NULL) <> (run_at IS NULL))
        )
        """
    )
    op.execute("CREATE INDEX ix_schedules_test ON schedules (performance_test_id)")
    op.execute("CREATE INDEX ix_schedules_due ON schedules (next_run_at) WHERE enabled")
    op.execute("ALTER TABLE schedules ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE schedules FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON schedules "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute(
        "CREATE POLICY cross_organisation ON schedules TO plimsoll_auth "
        "USING (current_user = 'plimsoll_auth')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON schedules TO plimsoll_app")

    # Null for every run that was asked for by somebody.
    op.execute(
        "ALTER TABLE test_runs ADD COLUMN schedule_id UUID, ADD COLUMN scheduled_for TIMESTAMPTZ"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_test_runs_scheduled ON test_runs (schedule_id, scheduled_for) "
        "WHERE schedule_id IS NOT NULL"
    )

    # Which are due, over every organisation, which no one of them can ask. Each is held
    # for two minutes: another worker leaves it alone, and one that died with it in hand
    # is not waited for longer than that.
    op.execute(
        """
        CREATE FUNCTION maintenance_claim_schedules(p_limit int)
        RETURNS TABLE (id uuid, organization_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH due AS MATERIALIZED (
                SELECT s.id FROM schedules s
                WHERE s.enabled AND s.next_run_at <= now()
                  AND (s.not_before IS NULL OR s.not_before <= now())
                ORDER BY s.next_run_at LIMIT p_limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE schedules s SET not_before = now() + INTERVAL '2 minutes'
            FROM due WHERE s.id = due.id
            RETURNING s.id, s.organization_id
        $$
        """
    )
    op.execute("GRANT SELECT, UPDATE ON schedules TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_claim_schedules(int) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_claim_schedules(int) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION maintenance_claim_schedules(int) TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintenance_claim_schedules(int)")
    op.execute("DROP INDEX IF EXISTS uq_test_runs_scheduled")
    op.execute("ALTER TABLE test_runs DROP COLUMN schedule_id, DROP COLUMN scheduled_for")
    op.execute("DROP TABLE IF EXISTS schedules")
