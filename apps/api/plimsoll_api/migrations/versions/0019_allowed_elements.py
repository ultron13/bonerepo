"""Elements of a plan an organisation permits by name.

Revision ID: 0019_allowed_elements
Revises: 0018_baselines_per_test
"""

from __future__ import annotations

from alembic import op

revision = "0019_allowed_elements"
down_revision = "0018_baselines_per_test"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE target_policies ADD COLUMN allowed_elements JSONB NOT NULL DEFAULT '[]'::jsonb"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE target_policies DROP COLUMN allowed_elements")
