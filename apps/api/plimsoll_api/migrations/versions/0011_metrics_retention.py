"""Metrics stop growing for ever.

This added a TimescaleDB retention policy. 0015 replaced it with a function the
worker calls, so a new database has nothing to do here, and one that ran this
has its policy's interval carried over there.

Revision ID: 0011_metrics_retention
Revises: 0010_identity_providers
"""

from __future__ import annotations

revision = "0011_metrics_retention"
down_revision = "0010_identity_providers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
