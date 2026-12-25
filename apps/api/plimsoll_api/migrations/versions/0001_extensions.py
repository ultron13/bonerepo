"""Baseline grants.

This used to create the timescaledb and uuid-ossp extensions. Nothing needs
either since 0015, and most managed services do not offer the first, so a new
database is no longer asked for them (ADR-0008).

Revision ID: 0001_extensions
Revises:
"""

from __future__ import annotations

from alembic import op

revision = "0001_extensions"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Anything plimsoll_owner creates from here on is usable by the runtime role.
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE plimsoll_owner IN SCHEMA public "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO plimsoll_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE plimsoll_owner IN SCHEMA public "
        "GRANT USAGE, SELECT ON SEQUENCES TO plimsoll_app"
    )


def downgrade() -> None:
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE plimsoll_owner IN SCHEMA public "
        "REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM plimsoll_app"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE plimsoll_owner IN SCHEMA public "
        "REVOKE USAGE, SELECT ON SEQUENCES FROM plimsoll_app"
    )
