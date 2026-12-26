"""An event is kept until whoever asked for it has it.

It was offered to a queue after the fact: a queue that was away lost it, a change that
was rolled back had already been announced, and a receiver that was away for ten seconds
was cut off. Now the event is a row, written with the change it is about, and is deleted
when the receiver has it.

Revision ID: 0023_webhook_deliveries
Revises: 0022_schedules
"""

from __future__ import annotations

from alembic import op

revision = "0023_webhook_deliveries"
down_revision = "0022_schedules"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE webhook_subscriptions "
        "ADD COLUMN not_before TIMESTAMPTZ, ADD COLUMN failing_since TIMESTAMPTZ, "
        "ADD COLUMN last_error TEXT, ADD COLUMN last_sent_at TIMESTAMPTZ"
    )
    op.execute(
        """
        CREATE TABLE webhook_deliveries (
            id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            seq              BIGINT GENERATED ALWAYS AS IDENTITY,
            organization_id  UUID NOT NULL,
            webhook_id       UUID NOT NULL REFERENCES webhook_subscriptions (id) ON DELETE CASCADE,
            body             TEXT NOT NULL,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_webhook_deliveries_next ON webhook_deliveries (webhook_id, seq)")
    op.execute("ALTER TABLE webhook_deliveries ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE webhook_deliveries FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON webhook_deliveries "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    for table in ("webhook_deliveries", "webhook_subscriptions"):
        op.execute(
            f"CREATE POLICY cross_organisation ON {table} TO plimsoll_auth "
            "USING (current_user = 'plimsoll_auth')"
        )
    op.execute("GRANT SELECT, INSERT, DELETE ON webhook_deliveries TO plimsoll_app")

    # Which receivers have something waiting, over every organisation. A receiver is
    # taken and not an event, so what one is sent keeps its order and one that is away
    # costs one attempt at a time, however much waits for it.
    op.execute(
        """
        CREATE FUNCTION maintenance_claim_webhooks(p_limit int, p_hold_seconds int)
        RETURNS TABLE (id uuid, organization_id uuid)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH due AS MATERIALIZED (
                SELECT s.id FROM webhook_subscriptions s
                WHERE s.status = 'ACTIVE'
                  AND (s.not_before IS NULL OR s.not_before <= now())
                  AND EXISTS (SELECT FROM webhook_deliveries d WHERE d.webhook_id = s.id)
                ORDER BY s.not_before NULLS FIRST LIMIT p_limit
                FOR UPDATE SKIP LOCKED
            )
            UPDATE webhook_subscriptions s
            SET not_before = now() + p_hold_seconds * INTERVAL '1 second'
            FROM due WHERE s.id = due.id
            RETURNING s.id, s.organization_id
        $$
        """
    )
    op.execute("GRANT SELECT ON webhook_deliveries TO plimsoll_auth")
    op.execute("GRANT SELECT, UPDATE ON webhook_subscriptions TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_claim_webhooks(int, int) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_claim_webhooks(int, int) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION maintenance_claim_webhooks(int, int) TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintenance_claim_webhooks(int, int)")
    op.execute("DROP TABLE IF EXISTS webhook_deliveries")
    op.execute("DROP POLICY IF EXISTS cross_organisation ON webhook_subscriptions")
    op.execute("REVOKE SELECT, UPDATE ON webhook_subscriptions FROM plimsoll_auth")
    op.execute(
        "ALTER TABLE webhook_subscriptions DROP COLUMN not_before, DROP COLUMN failing_since, "
        "DROP COLUMN last_error, DROP COLUMN last_sent_at"
    )
