"""Results can be sent to InfluxDB.

A destination is where one organisation wants its results. An export is one run's
progress towards one destination, kept here and not in a queue: whatever is lost
on the way is still in `performance_metrics`, so a worker that dies or a receiver
that is away costs time and not data.

Revision ID: 0016_result_destinations
Revises: 0015_plain_postgres
"""

from __future__ import annotations

from alembic import op

revision = "0016_result_destinations"
down_revision = "0015_plain_postgres"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"
TABLES = ["result_destinations", "result_exports"]


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE result_destinations (
            id                UUID PRIMARY KEY,
            organization_id   UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
            name              VARCHAR(255) NOT NULL,
            kind              VARCHAR(20) NOT NULL,
            url               VARCHAR(2048) NOT NULL,
            token_ciphertext  BYTEA,
            token_key_ref     VARCHAR(255),
            last_sent_at      TIMESTAMPTZ,
            last_error        TEXT,
            created_by        UUID,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (organization_id, name)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE result_exports (
            destination_id   UUID NOT NULL REFERENCES result_destinations (id) ON DELETE CASCADE,
            run_id           UUID NOT NULL REFERENCES test_runs (id) ON DELETE CASCADE,
            organization_id  UUID NOT NULL,
            sent_through     TIMESTAMPTZ,
            attempts         INT NOT NULL DEFAULT 0,
            finished         BOOLEAN NOT NULL DEFAULT FALSE,
            due_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (destination_id, run_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_result_exports_run ON result_exports (run_id)")
    op.execute("CREATE INDEX ix_result_exports_due ON result_exports (due_at) WHERE NOT finished")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
        )
        op.execute(
            f"CREATE POLICY cross_organisation ON {table} TO plimsoll_auth "
            f"USING (current_user = 'plimsoll_auth')"
        )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON result_destinations TO plimsoll_app")
    op.execute("GRANT SELECT, UPDATE ON result_exports TO plimsoll_app")

    # What to send next, for every organisation at once, which no one of them can
    # ask. It takes what it returns: `due_at` moves on, so another worker does not
    # send the same, and what a dead worker took comes round again.
    #
    # Only runs begun since the destination was made, and only for a day after they
    # end: a receiver gone longer than that is not coming back for them.
    op.execute(
        """
        CREATE FUNCTION maintenance_claim_exports(p_limit int, p_hold interval)
        RETURNS TABLE (destination_id uuid, run_id uuid, organization_id uuid)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        #variable_conflict use_column
        BEGIN
            INSERT INTO result_exports (destination_id, run_id, organization_id)
            SELECT d.id, r.id, r.organization_id
            FROM result_destinations d
            JOIN test_runs r ON r.organization_id = d.organization_id
            WHERE r.created_at > d.created_at
              AND r.started_at IS NOT NULL
              AND (r.ended_at IS NULL OR r.ended_at > now() - INTERVAL '1 day')
              -- ON CONFLICT alone would wait for a worker that is claiming it.
              AND NOT EXISTS (
                SELECT FROM result_exports x WHERE x.destination_id = d.id AND x.run_id = r.id
              )
            ON CONFLICT DO NOTHING;

            RETURN QUERY
            -- Materialized: read twice, it would lock twice as many.
            WITH due AS MATERIALIZED (
                SELECT x.destination_id, x.run_id FROM result_exports x
                JOIN test_runs r ON r.id = x.run_id
                WHERE NOT x.finished AND x.due_at <= now()
                  AND (r.ended_at IS NULL OR r.ended_at > now() - INTERVAL '1 day')
                ORDER BY x.due_at LIMIT p_limit
                FOR UPDATE OF x SKIP LOCKED
            )
            UPDATE result_exports e SET due_at = now() + p_hold
            FROM due
            WHERE e.destination_id = due.destination_id AND e.run_id = due.run_id
            RETURNING e.destination_id, e.run_id, e.organization_id;
        END
        $$
        """
    )
    op.execute("GRANT SELECT ON result_destinations TO plimsoll_auth")
    op.execute("GRANT SELECT, INSERT, UPDATE ON result_exports TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_claim_exports(int, interval) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_claim_exports(int, interval) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION maintenance_claim_exports(int, interval) TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintenance_claim_exports(int, interval)")
    op.execute("DROP TABLE IF EXISTS result_exports")
    op.execute("DROP TABLE IF EXISTS result_destinations")
