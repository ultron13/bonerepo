"""Roles from the groups of single sign-on. ADR-0015.

`group_roles` says which role a group has, in one project or in the organisation.
`user_groups` says who a sign-in found in which of those groups, and when. A role is worked
out from the two when it is asked for, by the views below and by the rule on `projects`.

Nobody gains or loses anything here: the administrators' group is carried over, and whoever
is an administrator stays one until they next sign in, as before.

Revision ID: 0031_roles_from_groups
Revises: 0030_host_keys
"""

from __future__ import annotations

from alembic import op

revision = "0031_roles_from_groups"
down_revision = "0030_host_keys"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"
REACH = "current_setting('app.reach', true)"
PERSON = f"CASE WHEN {REACH} ~ '^(org|guest):' THEN split_part({REACH}, ':', 2)::uuid END"
NEW = ["group_roles", "user_groups"]
# As in 0027: the owner of a table that is FORCEd would see no row of it below.
FORCED = ["projects", "users", "identity_providers"]

# As 0028 left it, with the keys that are for some projects.
BEFORE = f"""
    {REACH} = 'all'
    OR (access = 'ORGANIZATION'
        AND (COALESCE({REACH}, '') = '' OR {REACH} LIKE 'org:%'))
    OR id IN (SELECT m.project_id FROM project_members m WHERE m.user_id = {PERSON})
    OR id IN (SELECT unnest(k.project_ids) FROM api_keys k
              WHERE k.id = CASE WHEN {REACH} LIKE 'key:%'
                                THEN split_part({REACH}, ':', 2)::uuid END)
"""  # noqa: S608

# What was not confirmed for this long has ended.
RECENT = "g.seen_at > now() - interval '30 days'"
IN_A_GROUP = """
    user_groups g JOIN group_roles r
      ON r.organization_id = g.organization_id AND r.group_name = g.group_name
"""
BY_GROUP = f"""
    OR id IN (SELECT r.project_id FROM {IN_A_GROUP}
              WHERE g.user_id = {PERSON} AND {RECENT} AND r.project_id IS NOT NULL)
"""  # noqa: S608


def _rank(role: str) -> str:
    """Null for a role that nobody knows, which permits nothing."""
    order = "'GUEST','VIEWER','TESTER','PERFORMANCE_ENGINEER','PROJECT_ADMIN','ORG_ADMIN'"
    return f"array_position(ARRAY[{order}], {role}::text)"


def _force(on: bool, tables: list[str]) -> None:
    for table in tables:
        op.execute(f"ALTER TABLE {table} {'FORCE' if on else 'NO FORCE'} ROW LEVEL SECURITY")


def upgrade() -> None:
    _force(False, FORCED)

    op.execute(
        """
        CREATE TABLE group_roles (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            project_id UUID,
            group_name VARCHAR(256) NOT NULL CHECK (group_name <> ''),
            name VARCHAR(255),
            role VARCHAR(50) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT fk_group_roles_project FOREIGN KEY (organization_id, project_id)
                REFERENCES projects (organization_id, id) ON DELETE CASCADE,
            CONSTRAINT uq_group_roles
                UNIQUE NULLS NOT DISTINCT (organization_id, group_name, project_id),
            CONSTRAINT ck_group_roles_role CHECK (
                role IN ('PERFORMANCE_ENGINEER', 'TESTER', 'VIEWER')
                OR project_id IS NULL AND role IN ('ORG_ADMIN', 'GUEST')
                OR project_id IS NOT NULL AND role = 'PROJECT_ADMIN')
        )
        """
    )
    op.execute("CREATE INDEX ix_group_roles_project ON group_roles (project_id)")
    op.execute(
        """
        CREATE TABLE user_groups (
            organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            user_id UUID NOT NULL,
            group_name VARCHAR(256) NOT NULL,
            issuer VARCHAR(512) NOT NULL,
            seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, group_name),
            CONSTRAINT fk_user_groups_user FOREIGN KEY (organization_id, user_id)
                REFERENCES users (organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_user_groups_group ON user_groups (organization_id, group_name)")
    # Who is in a group is kept for as long as the group has a role, whatever took it away:
    # somebody here, or a project that is gone.
    op.execute(
        """
        CREATE FUNCTION forget_group_without_role() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            DELETE FROM public.user_groups g
            WHERE g.organization_id = OLD.organization_id AND g.group_name = OLD.group_name
              AND NOT EXISTS (SELECT FROM public.group_roles r
                  WHERE r.organization_id = OLD.organization_id
                    AND r.group_name = OLD.group_name);
            RETURN NULL;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER forget_group_without_role AFTER DELETE ON group_roles FOR EACH ROW "
        "EXECUTE FUNCTION forget_group_without_role()"
    )

    # Everybody has a role, and until now nothing said whether a person had given it. Those
    # who came by single sign-on and are viewers were made that by signing in.
    op.execute("ALTER TABLE users ADD COLUMN org_role_by_hand BOOLEAN NOT NULL DEFAULT true")
    op.execute(
        "UPDATE users SET org_role_by_hand = false "
        "WHERE password_hash IS NULL AND org_role = 'VIEWER'"
    )
    op.execute(
        "INSERT INTO group_roles (organization_id, group_name, role) "
        "SELECT organization_id, admin_group, 'ORG_ADMIN' FROM identity_providers "
        "WHERE admin_group <> ''"
    )

    for table in NEW:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO plimsoll_app")
    op.execute(f"ALTER POLICY reach ON projects USING ({BEFORE} {BY_GROUP})")

    # With the rights of whoever asks, so that every policy above holds for them as well.
    op.execute(
        f"""
        CREATE VIEW project_roles WITH (security_invoker = true) AS
        SELECT organization_id, project_id, user_id,
               (array_agg(role ORDER BY {_rank("role")} DESC NULLS LAST))[1] AS role,
               max(role) FILTER (WHERE by_hand) AS given_role,
               COALESCE(array_agg(DISTINCT group_name) FILTER (WHERE NOT by_hand), '{{}}')
                   AS group_names,
               min(created_at) AS created_at
        FROM (
            SELECT organization_id, project_id, user_id, role::text, true AS by_hand,
                   NULL::text AS group_name, created_at
            FROM project_members
            UNION ALL
            SELECT r.organization_id, r.project_id, g.user_id, r.role::text, false,
                   COALESCE(r.name, r.group_name)::text, r.created_at
            FROM {IN_A_GROUP} WHERE r.project_id IS NOT NULL AND {RECENT}
        ) every
        GROUP BY organization_id, project_id, user_id
        """  # noqa: S608
    )
    # Administration does not end for everybody by nobody signing in: if no other is left,
    # whoever was confirmed last keeps it. Somebody has to be able to mend the provider.
    last_administrator = f"""
        r.role = 'ORG_ADMIN'
        AND NOT EXISTS (SELECT FROM users o WHERE o.organization_id = u.organization_id
                        AND o.status = 'ACTIVE' AND o.org_role = 'ORG_ADMIN')
        AND u.id = (SELECT g.user_id FROM {IN_A_GROUP} JOIN users o ON o.id = g.user_id
                    WHERE g.organization_id = u.organization_id AND r.project_id IS NULL
                      AND r.role = 'ORG_ADMIN' AND o.status = 'ACTIVE'
                    ORDER BY g.seen_at DESC, g.user_id LIMIT 1)
    """  # noqa: S608
    op.execute(
        f"""
        CREATE VIEW people WITH (security_invoker = true) AS
        SELECT u.id, u.organization_id, u.email, u.name, u.status, u.created_at,
               CASE WHEN b.role IS NULL THEN u.org_role
                    WHEN u.org_role_by_hand AND {_rank("u.org_role")} >= {_rank("b.role")}
                        THEN u.org_role
                    ELSE b.role END AS org_role,
               CASE WHEN u.org_role_by_hand THEN u.org_role END AS given_role,
               COALESCE(b.group_names, '{{}}') AS group_names
        FROM users u LEFT JOIN LATERAL (
            SELECT (array_agg(r.role::text ORDER BY {_rank("r.role")} DESC))[1] AS role,
                   array_agg(DISTINCT COALESCE(r.name, r.group_name)::text) AS group_names
            FROM {IN_A_GROUP}
            WHERE g.user_id = u.id AND r.project_id IS NULL
              AND ({RECENT} OR ({last_administrator}))
        ) b ON true
        """  # noqa: S608
    )
    op.execute("GRANT SELECT ON project_roles, people TO plimsoll_app")

    _force(True, FORCED + NEW)


def downgrade() -> None:
    # The version before finds an administrator in `users`, and at their next sign-in asks
    # the group again.
    _force(False, FORCED + NEW)
    op.execute(
        "UPDATE users u SET org_role = 'ORG_ADMIN' FROM people p "
        "WHERE p.id = u.id AND p.org_role = 'ORG_ADMIN'"
    )
    op.execute("DROP VIEW people, project_roles")
    op.execute(f"ALTER POLICY reach ON projects USING ({BEFORE})")
    op.execute("DROP TABLE user_groups, group_roles")
    op.execute("DROP FUNCTION forget_group_without_role()")
    op.execute("ALTER TABLE users DROP COLUMN org_role_by_hand")
    _force(True, FORCED)
