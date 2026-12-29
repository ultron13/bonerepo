"""The SSH keys of the Git host that a stored key belongs to.

A key for SSH is good for one host. By which key that host shows itself is remembered from
the first time, or given with the secret, and asked for each time after. Null is not known
yet, which is what everything here already is. Old code beside this schema does not look.

Revision ID: 0030_host_keys
Revises: 0029_project_members
"""

from __future__ import annotations

from alembic import op

revision = "0030_host_keys"
down_revision = "0029_project_members"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE credentials ADD COLUMN host_keys TEXT[] "
        "CONSTRAINT ck_credentials_host_keys "
        "CHECK (kind = 'GIT_SSH_KEY' AND cardinality(host_keys) > 0 OR host_keys IS NULL)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE credentials DROP COLUMN host_keys")
