"""Secrets and API keys that are for some projects and not for all.

A closed project is not closed while every plan in the organisation can ask for its
variables by name, or a pipeline's key opens all of them. What is here already is for
every project, and stays so. See ADR-0014.

Revision ID: 0028_project_secrets
Revises: 0027_project_reach
"""

from __future__ import annotations

from alembic import op

revision = "0028_project_secrets"
down_revision = "0027_project_reach"
branch_labels = None
depends_on = None

REACH = "current_setting('app.reach', true)"
SHARED = "credentials_organization_id_name_key"

# As 0027 has it. The third way to see a project is what this adds.
PEOPLE = f"""
    {REACH} = 'all'
    OR (access = 'ORGANIZATION'
        AND (COALESCE({REACH}, '') = '' OR {REACH} LIKE 'org:%'))
    OR id IN (
        SELECT m.project_id FROM project_members m
        WHERE m.user_id = CASE WHEN {REACH} ~ '^(org|guest):'
                               THEN split_part({REACH}, ':', 2)::uuid END
    )
"""  # noqa: S608
KEYS = f"""
    OR id IN (
        SELECT unnest(k.project_ids) FROM api_keys k
        WHERE k.id = CASE WHEN {REACH} LIKE 'key:%'
                          THEN split_part({REACH}, ':', 2)::uuid END
    )
"""  # noqa: S608

FORCED = ["projects", "credentials", "api_keys"]


def _force(on: bool) -> None:
    for table in FORCED:
        op.execute(f"ALTER TABLE {table} {'FORCE' if on else 'NO FORCE'} ROW LEVEL SECURITY")


def _find_key(where: str) -> None:
    """What 0.1.6 asks. `where` is empty as it was made in 0008."""
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION auth_api_key(p_key_hash text)
        RETURNS TABLE (id uuid, organization_id uuid, scopes text[])
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp STABLE AS $$
            SELECT id, organization_id, scopes
            FROM api_keys
            WHERE key_hash = p_key_hash
              AND revoked_at IS NULL
              AND (expires_at IS NULL OR expires_at > now())
              {where}
            LIMIT 1;
        $$
        """  # noqa: S608
    )


def upgrade() -> None:
    _force(False)

    op.execute("ALTER TABLE credentials ADD COLUMN project_id UUID")
    # The key names the organisation, because a plain one looks past row-level security.
    op.execute(
        "ALTER TABLE credentials ADD CONSTRAINT fk_credentials_project_org "
        "FOREIGN KEY (organization_id, project_id) REFERENCES projects (organization_id, id)"
    )
    # A project may have a secret of the same name as a shared one, and finds its own.
    op.execute(f"ALTER TABLE credentials DROP CONSTRAINT {SHARED}")
    op.execute(
        "ALTER TABLE credentials ADD CONSTRAINT uq_credentials_name "
        "UNIQUE NULLS NOT DISTINCT (organization_id, project_id, name)"
    )
    # A session that does not say for whom it is gets the shared ones only: old code beside
    # this schema would give a project's secret to every plan.
    op.execute(
        "CREATE POLICY reach ON credentials AS RESTRICTIVE TO plimsoll_app USING ("  # noqa: S608
        f"project_id IS NULL OR {REACH} = 'all' "
        f"OR (COALESCE({REACH}, '') <> '' AND project_id IN (SELECT id FROM projects)))"
    )

    # Null is every project. None at all is refused, because it is what a list of projects
    # that are gone could be mistaken for.
    op.execute(
        "ALTER TABLE api_keys ADD COLUMN project_ids UUID[] "
        "CONSTRAINT ck_api_keys_projects CHECK (cardinality(project_ids) > 0)"
    )
    op.execute(f"ALTER POLICY reach ON projects USING ({PEOPLE} {KEYS})")

    # Old code would let a project's key into everything, so to old code there is no such key.
    _find_key("AND project_ids IS NULL")
    op.execute(
        """
        CREATE FUNCTION auth_find_api_key(p_key_hash text)
        RETURNS TABLE (id uuid, organization_id uuid, scopes text[], for_projects boolean)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp STABLE AS $$
            SELECT id, organization_id, scopes, project_ids IS NOT NULL
            FROM api_keys
            WHERE key_hash = p_key_hash
              AND revoked_at IS NULL
              AND (expires_at IS NULL OR expires_at > now())
            LIMIT 1;
        $$
        """
    )
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION auth_find_api_key(text) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION auth_find_api_key(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION auth_find_api_key(text) TO plimsoll_app")

    _force(True)


def downgrade() -> None:
    _force(False)
    op.execute(
        """
        DO $$
        DECLARE found text;
        BEGIN
            SELECT string_agg(name, ', ' ORDER BY name) INTO found
            FROM credentials WHERE project_id IS NOT NULL;
            IF found IS NOT NULL THEN
                RAISE EXCEPTION 'Going back would share these secrets with every project: %. '
                    'Delete them first, or stay on this version.', found;
            END IF;
            SELECT string_agg(name, ', ' ORDER BY name) INTO found
            FROM api_keys WHERE project_ids IS NOT NULL AND revoked_at IS NULL
              AND (expires_at IS NULL OR expires_at > now());
            IF found IS NOT NULL THEN
                RAISE EXCEPTION 'Going back would open every project to these API keys: %. '
                    'Revoke them first, or stay on this version.', found;
            END IF;
        END $$
        """
    )
    op.execute("DROP FUNCTION auth_find_api_key(text)")
    _find_key("")
    op.execute(f"ALTER POLICY reach ON projects USING ({PEOPLE})")
    op.execute("ALTER TABLE api_keys DROP COLUMN project_ids")
    op.execute("DROP POLICY reach ON credentials")
    op.execute("ALTER TABLE credentials DROP CONSTRAINT uq_credentials_name")
    op.execute("ALTER TABLE credentials DROP COLUMN project_id")
    op.execute(f"ALTER TABLE credentials ADD CONSTRAINT {SHARED} UNIQUE (organization_id, name)")
    _force(True)
