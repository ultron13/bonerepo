"""Which sessions began at the identity provider. ADR-0015.

Those have to be confirmed there again after some hours, and one that began with a password
does not. What is here already is not known, and is taken for one with a password, except
for people who have none: theirs began at the provider whatever this says.

Revision ID: 0032_sessions_by_sign_on
Revises: 0031_roles_from_groups
"""

from __future__ import annotations

from alembic import op

revision = "0032_sessions_by_sign_on"
down_revision = "0031_roles_from_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE refresh_token_families ADD COLUMN by_sign_on BOOLEAN NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE refresh_token_families DROP COLUMN by_sign_on")
