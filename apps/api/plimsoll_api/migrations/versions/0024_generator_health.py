"""How each generator was while it measured: short of the processor, or with a wrong clock.

Revision ID: 0024_generator_health
Revises: 0023_webhook_deliveries
"""

from __future__ import annotations

from alembic import op

revision = "0024_generator_health"
down_revision = "0023_webhook_deliveries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE run_generators ADD COLUMN health JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE run_generators DROP COLUMN health")
