"""Slack, Teams and email, when a run ends.

A channel is where. A notification is one run's on its way to one channel, kept here
and not in a queue: a worker that dies or a service that is away costs time, and
nobody is left waiting for a word that was dropped.

Revision ID: 0020_notifications
Revises: 0019_allowed_elements
"""

from __future__ import annotations

from alembic import op

revision = "0020_notifications"
down_revision = "0019_allowed_elements"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"
TABLES = ["notification_channels", "notifications"]


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE notification_channels (
            id                 UUID PRIMARY KEY,
            organization_id    UUID NOT NULL REFERENCES organizations (id) ON DELETE CASCADE,
            project_id         UUID REFERENCES projects (id) ON DELETE CASCADE,
            name               VARCHAR(255) NOT NULL,
            kind               VARCHAR(20) NOT NULL,
            tell               VARCHAR(20) NOT NULL,
            shown              VARCHAR(255) NOT NULL,
            target_ciphertext  BYTEA NOT NULL,
            target_key_ref     VARCHAR(255) NOT NULL,
            last_sent_at       TIMESTAMPTZ,
            last_error         TEXT,
            created_by         UUID,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
            UNIQUE (organization_id, name)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE notifications (
            channel_id       UUID NOT NULL REFERENCES notification_channels (id) ON DELETE CASCADE,
            run_id           UUID NOT NULL REFERENCES test_runs (id) ON DELETE CASCADE,
            organization_id  UUID NOT NULL,
            attempts         INT NOT NULL DEFAULT 0,
            finished         BOOLEAN NOT NULL DEFAULT FALSE,
            due_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (channel_id, run_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_notifications_run ON notifications (run_id)")
    op.execute("CREATE INDEX ix_notifications_due ON notifications (due_at) WHERE NOT finished")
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
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON notification_channels TO plimsoll_app")
    op.execute("GRANT SELECT, UPDATE ON notifications TO plimsoll_app")

    # What to send next, for every organisation at once, which no one of them can ask.
    # It takes what it returns, as maintenance_claim_exports does: another worker does
    # not send the same, and what a dead one took comes round again. Each time later
    # than the last: a minute, four, nine.
    #
    # Only runs that ended since the channel was made, and in the last six hours. News
    # older than that is not news. A cancelled run was ended by somebody who knows.
    op.execute(
        """
        CREATE FUNCTION maintenance_claim_notifications(p_limit int, p_attempts int)
        RETURNS TABLE (channel_id uuid, run_id uuid, organization_id uuid, attempts int)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
        #variable_conflict use_column
        BEGIN
            INSERT INTO notifications (channel_id, run_id, organization_id)
            SELECT c.id, r.id, r.organization_id
            FROM notification_channels c
            JOIN test_runs r ON r.organization_id = c.organization_id
            WHERE r.ended_at > GREATEST(c.created_at, now() - INTERVAL '6 hours')
              AND r.status IN ('COMPLETED', 'FAILED')
              AND (c.project_id IS NULL OR c.project_id = r.project_id)
              AND NOT EXISTS (
                SELECT FROM notifications n WHERE n.channel_id = c.id AND n.run_id = r.id
              )
            ON CONFLICT DO NOTHING;

            RETURN QUERY
            -- Materialized: read twice, it would lock twice as many.
            WITH due AS MATERIALIZED (
                SELECT n.channel_id, n.run_id FROM notifications n
                WHERE NOT n.finished AND n.due_at <= now() AND n.attempts < p_attempts
                ORDER BY n.due_at LIMIT p_limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE notifications n
            SET attempts = n.attempts + 1,
                due_at = now() + (n.attempts + 1) * (n.attempts + 1) * INTERVAL '1 minute'
            FROM due
            WHERE n.channel_id = due.channel_id AND n.run_id = due.run_id
            RETURNING n.channel_id, n.run_id, n.organization_id, n.attempts;
        END
        $$
        """
    )
    op.execute("GRANT SELECT ON notification_channels TO plimsoll_auth")
    op.execute("GRANT SELECT, INSERT, UPDATE ON notifications TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_claim_notifications(int, int) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_claim_notifications(int, int) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION maintenance_claim_notifications(int, int) TO plimsoll_app"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintenance_claim_notifications(int, int)")
    op.execute("DROP TABLE IF EXISTS notifications")
    op.execute("DROP TABLE IF EXISTS notification_channels")
