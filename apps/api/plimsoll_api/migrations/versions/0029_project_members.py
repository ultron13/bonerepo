"""Roles in a project, and guests.

The tables were ready. This holds a new member to a role that means something. An older
row is left as it is: a role that nobody knows permits nothing.

Revision ID: 0029_project_members
Revises: 0028_project_secrets
"""

from __future__ import annotations

from alembic import op

revision = "0029_project_members"
down_revision = "0028_project_secrets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE project_members ADD CONSTRAINT ck_members_role CHECK (role IN "
        "('PROJECT_ADMIN', 'PERFORMANCE_ENGINEER', 'TESTER', 'VIEWER')) NOT VALID"
    )


def downgrade() -> None:
    # The version before cannot show somebody whose role it does not know, and its page of
    # people would fail for everybody.
    op.execute("ALTER TABLE users NO FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        DO $$
        DECLARE found bigint;
        BEGIN
            SELECT count(*) INTO found FROM users WHERE org_role = 'GUEST';
            IF found > 0 THEN
                RAISE EXCEPTION 'The version before knows no guests, and there are %. '
                    'Give them another role first, or stay on this version.', found;
            END IF;
        END $$
        """
    )
    op.execute("ALTER TABLE users FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE project_members DROP CONSTRAINT ck_members_role")
