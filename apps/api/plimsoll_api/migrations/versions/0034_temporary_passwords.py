"""A password that somebody else chose is good for one thing: choosing one's own.

The interface said so, and nothing did it. Whoever was invited could go on with the password
that an administrator had read and passed on.

Everybody who is here already keeps the password they have.

Revision ID: 0034_temporary_passwords
Revises: 0033_user_identities
"""

from __future__ import annotations

from alembic import op

revision = "0034_temporary_passwords"
down_revision = "0033_user_identities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE users ADD COLUMN password_temporary BOOLEAN NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE users DROP COLUMN password_temporary")
