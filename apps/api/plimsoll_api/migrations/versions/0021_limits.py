"""How much one project, and one organisation, may do.

NULL is no limit, which is what everybody had. A project's `target_allowlist` is
different: NULL is "as the organisation says", and an empty list is nothing at all.

Revision ID: 0021_limits
Revises: 0020_notifications
"""

from __future__ import annotations

from alembic import op

revision = "0021_limits"
down_revision = "0020_notifications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE target_policies "
        "ADD COLUMN max_virtual_users INTEGER CHECK (max_virtual_users > 0), "
        "ADD COLUMN max_duration_seconds INTEGER CHECK (max_duration_seconds > 0), "
        "ADD COLUMN projects_need_targets BOOLEAN NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE projects "
        "ADD COLUMN target_allowlist JSONB, "
        "ADD COLUMN max_virtual_users INTEGER CHECK (max_virtual_users > 0), "
        "ADD COLUMN max_duration_seconds INTEGER CHECK (max_duration_seconds > 0)"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE projects DROP COLUMN target_allowlist, DROP COLUMN max_virtual_users, "
        "DROP COLUMN max_duration_seconds"
    )
    op.execute(
        "ALTER TABLE target_policies DROP COLUMN max_virtual_users, "
        "DROP COLUMN max_duration_seconds, DROP COLUMN projects_need_targets"
    )
