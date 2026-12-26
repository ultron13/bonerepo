"""What a run's charts are drawn from, kept with the run.

A chart needs a percentile for each of its points, and that is a merge of every window in
it: seconds of work for a long run, and impossible once the windows are past their
retention. So the points are made while the run goes on, and made again when it ends.

Revision ID: 0025_run_timelines
Revises: 0024_generator_health
"""

from __future__ import annotations

from alembic import op

revision = "0025_run_timelines"
down_revision = "0024_generator_health"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"


def upgrade() -> None:
    # One row for each transaction, and one with no name for all requests together.
    op.execute(
        """
        CREATE TABLE run_timelines (
            run_id           UUID NOT NULL REFERENCES test_runs (id) ON DELETE CASCADE,
            organization_id  UUID NOT NULL,
            transaction      VARCHAR(255) NOT NULL,
            points           JSONB NOT NULL,
            through          TIMESTAMPTZ NOT NULL,
            complete         BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (run_id, transaction)
        )
        """
    )
    op.execute("ALTER TABLE run_timelines ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE run_timelines FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON run_timelines "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON run_timelines TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS run_timelines")
