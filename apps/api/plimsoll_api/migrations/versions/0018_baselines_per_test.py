"""A baseline belongs to a test, and there is one of them.

The table has been here since the first schema and nothing has ever written to it,
so its shape can still change. A name and a description were for choosing among
several. What a pipeline needs is *the* run to be no worse than.

Revision ID: 0018_baselines_per_test
Revises: 0017_samples_measured
"""

from __future__ import annotations

from alembic import op

revision = "0018_baselines_per_test"
down_revision = "0017_samples_measured"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE baselines
            DROP COLUMN name,
            DROP COLUMN description,
            ADD COLUMN performance_test_id UUID NOT NULL
                REFERENCES performance_tests (id) ON DELETE CASCADE,
            ADD COLUMN tolerance_percent INT NOT NULL
                CHECK (tolerance_percent BETWEEN 1 AND 100),
            ADD COLUMN gate BOOLEAN NOT NULL DEFAULT FALSE,
            ADD CONSTRAINT uq_baselines_test UNIQUE (performance_test_id)
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM baselines")
    op.execute(
        """
        ALTER TABLE baselines
            DROP CONSTRAINT uq_baselines_test,
            DROP COLUMN gate,
            DROP COLUMN tolerance_percent,
            DROP COLUMN performance_test_id,
            ADD COLUMN description TEXT,
            ADD COLUMN name VARCHAR(255) NOT NULL
        """
    )
