"""Who somebody is at the identity provider, by its permanent id and not by an address.

An address can be given to somebody new. Until now they came into the account of whoever had
it before.

Each sign-in has written the id into the audit log, so whoever signed in before is known
already. Somebody who is not in there any more, because the log was cleaned, is known from
their next sign-in on.

Revision ID: 0033_user_identities
Revises: 0032_sessions_by_sign_on
"""

from __future__ import annotations

from alembic import op

revision = "0033_user_identities"
down_revision = "0032_sessions_by_sign_on"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"
# As in 0027: the owner of a table that is FORCEd would see no row of it below.
FORCED = ["audit_logs", "identity_providers", "users"]


def _force(on: bool, tables: list[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} {'FORCE' if on else 'NO FORCE'} ROW LEVEL SECURITY")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE user_identities (
            organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            issuer VARCHAR(512) NOT NULL,
            subject VARCHAR(512) NOT NULL,
            client_id VARCHAR(512) NOT NULL,
            other_subject VARCHAR(512),
            other_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (organization_id, issuer, subject),
            CONSTRAINT uq_user_identities_user UNIQUE (user_id, issuer),
            CONSTRAINT fk_user_identities_user FOREIGN KEY (organization_id, user_id)
                REFERENCES users (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    _force(False, FORCED)
    op.execute(
        """
        INSERT INTO user_identities (organization_id, user_id, issuer, subject, client_id)
        SELECT organization_id, user_id, issuer, subject, client_id FROM (
            SELECT DISTINCT ON (a.user_id) a.organization_id, a.user_id, i.issuer, i.client_id,
                   a.metadata ->> 'subject' AS subject, a.created_at
            FROM audit_logs a
            JOIN identity_providers i ON i.organization_id = a.organization_id
                 AND i.issuer = a.metadata ->> 'issuer'
            JOIN users u ON u.id = a.user_id AND u.organization_id = a.organization_id
            WHERE a.action = 'auth.sso_sign_in'
              AND length(a.metadata ->> 'subject') BETWEEN 1 AND 512
            ORDER BY a.user_id, a.created_at DESC
        ) latest
        ORDER BY created_at DESC
        ON CONFLICT DO NOTHING
        """
    )
    _force(True, FORCED)
    op.execute("ALTER TABLE user_identities ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE user_identities FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON user_identities "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON user_identities TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP TABLE user_identities")
