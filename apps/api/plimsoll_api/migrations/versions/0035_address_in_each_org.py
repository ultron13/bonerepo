"""An address is one person's in an organisation, and no longer in the whole installation.

Whoever invited an address first had it, and nothing asked whether it was theirs to invite.
One organisation could so keep the people of another out, who were not told why.

Sign-in found somebody by the address alone, and now finds everybody who has it. What it
reads goes through a function of its own. The one before stays for a version that is still
running while this is applied, and names one of them.

It does not go back while an address is in two organisations: one of the accounts has to be
given another first.

Revision ID: 0035_address_in_each_org
Revises: 0034_temporary_passwords
"""

from __future__ import annotations

from alembic import op

revision = "0035_address_in_each_org"
down_revision = "0034_temporary_passwords"
branch_labels = None
depends_on = None

FUNCTION = "auth_accounts_of(text)"


def upgrade() -> None:
    op.execute("CREATE UNIQUE INDEX uq_users_org_email ON users (organization_id, lower(email))")
    op.execute("CREATE INDEX ix_users_email ON users (email)")
    op.execute("DROP INDEX uq_users_email_lower")
    # Across organisations, because which one it is follows from the password. The name and
    # the slug are for asking somebody who has the same one in two, and only then.
    op.execute(
        """
        CREATE FUNCTION auth_accounts_of(p_email text)
        RETURNS TABLE (id uuid, organization_id uuid, password_hash text, status text,
                       organization_slug text, organization_name text)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, public, pg_temp
        AS $function$
            SELECT u.id, u.organization_id, u.password_hash, u.status, o.slug, o.name
            FROM users u JOIN organizations o ON o.id = u.organization_id
            WHERE u.email = lower(p_email)
            ORDER BY o.name, o.id;
        $function$
        """
    )
    # For as long as it takes to be given it, and no longer.
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO plimsoll_app")


def downgrade() -> None:
    op.execute("CREATE UNIQUE INDEX uq_users_email_lower ON users (lower(email))")
    op.execute(f"DROP FUNCTION {FUNCTION}")
    op.execute("DROP INDEX ix_users_email")
    op.execute("DROP INDEX uq_users_org_email")
