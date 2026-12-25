"""What each generator says it measured, to hold what arrived against.

Null for a generator that never got to say, and for every one before this.

Revision ID: 0017_samples_measured
Revises: 0016_result_destinations
"""

from __future__ import annotations

from alembic import op

revision = "0017_samples_measured"
down_revision = "0016_result_destinations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE run_generators ADD COLUMN samples_measured BIGINT")


def downgrade() -> None:
    op.execute("ALTER TABLE run_generators DROP COLUMN samples_measured")
