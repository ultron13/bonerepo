"""Which projects somebody can see, decided by the database.

One rule, on `projects`; every table that belongs to a project asks whether it can see
that project. Whoever opens a session says for whom, in `app.reach`:

    all              every project of the organisation
    org:<user>       open projects, and those the person is a member of
    guest:<user>     those the person is a member of
    (nothing)        open projects: old code beside this schema, or a mistake
    anything else    none

Every project is open, so nobody gains or loses anything here. See ADR-0014.

Revision ID: 0027_project_reach
Revises: 0026_run_verdicts
"""

from __future__ import annotations

from alembic import op

revision = "0027_project_reach"
down_revision = "0026_run_verdicts"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"
REACH = "current_setting('app.reach', true)"

# Know their project already.
WITH_A_PROJECT = [
    "performance_tests",
    "script_repos",
    "test_runs",
    "baselines",
    "project_run_counters",
]

# Know what they belong to, and get the project from there. Asking through the parent
# for each row took a hundred milliseconds where a column of their own takes five.
THROUGH_A_PARENT = [
    ("performance_test_plans", "performance_tests", "performance_test_id"),
    ("sla_rules", "performance_tests", "performance_test_id"),
    ("schedules", "performance_tests", "performance_test_id"),
    ("script_versions", "script_repos", "script_repo_id"),
    ("run_generators", "test_runs", "run_id"),
    ("run_errors", "test_runs", "run_id"),
    ("run_timelines", "test_runs", "run_id"),
    ("run_verdicts", "test_runs", "run_id"),
]

# FORCE binds the owner to its own policies, which would hide every row from the
# statements below. It is lifted for them and put back, in this one transaction.
FORCED = [
    "projects",
    # Not changed, but a new key is checked against it, by an owner who would see nobody.
    "users",
    "project_members",
    "performance_tests",
    "script_repos",
    "test_runs",
    *[child for child, _, _ in THROUGH_A_PARENT],
]


def _force(on: bool) -> None:
    for table in FORCED:
        op.execute(f"ALTER TABLE {table} {'FORCE' if on else 'NO FORCE'} ROW LEVEL SECURITY")


def upgrade() -> None:
    _force(False)

    op.execute(
        "ALTER TABLE projects ADD COLUMN access VARCHAR(20) NOT NULL DEFAULT 'ORGANIZATION' "
        "CONSTRAINT ck_projects_access CHECK (access IN ('ORGANIZATION', 'MEMBERS'))"
    )

    # The members asked `projects` for their organisation, and `projects` is about to ask
    # them. PostgreSQL refuses that circle, and with it every query on either. The keys
    # hold a member to one organisation: a plain one looks past row-level security.
    op.execute("ALTER TABLE projects ADD CONSTRAINT uq_projects_org UNIQUE (organization_id, id)")
    op.execute("ALTER TABLE users ADD CONSTRAINT uq_users_org UNIQUE (organization_id, id)")
    op.execute("ALTER TABLE project_members ADD COLUMN organization_id UUID")
    op.execute(
        "UPDATE project_members m SET organization_id = p.organization_id "
        "FROM projects p WHERE p.id = m.project_id"
    )
    op.execute("ALTER TABLE project_members ALTER COLUMN organization_id SET NOT NULL")
    op.execute(
        "ALTER TABLE project_members "
        "ADD CONSTRAINT fk_members_project_org FOREIGN KEY (organization_id, project_id) "
        "  REFERENCES projects (organization_id, id) ON DELETE CASCADE, "
        "ADD CONSTRAINT fk_members_user_org FOREIGN KEY (organization_id, user_id) "
        "  REFERENCES users (organization_id, id) ON DELETE CASCADE"
    )
    op.execute("CREATE INDEX ix_project_members_user ON project_members (user_id)")
    op.execute("DROP POLICY tenant_isolation ON project_members")
    op.execute(
        "CREATE POLICY tenant_isolation ON project_members "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )

    # By a trigger and not by whoever inserts, so that old code fills it in as well, and
    # so that no row can name another project than its parent's.
    op.execute(
        """
        CREATE FUNCTION project_of_parent() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $$
        BEGIN
            EXECUTE format('SELECT project_id FROM public.%I WHERE id = $1', TG_ARGV[0])
                INTO NEW.project_id USING (to_jsonb(NEW) ->> TG_ARGV[1])::uuid;
            RETURN NEW;
        END $$
        """
    )
    for child, parent, column in THROUGH_A_PARENT:
        op.execute(f"ALTER TABLE {child} ADD COLUMN project_id UUID")
        op.execute(
            f"CREATE TRIGGER project_of_parent BEFORE INSERT ON {child} FOR EACH ROW "
            f"EXECUTE FUNCTION project_of_parent('{parent}', '{column}')"
        )
        op.execute(
            f"UPDATE {child} c SET project_id = p.project_id "  # noqa: S608
            f"FROM {parent} p WHERE p.id = c.{column}"
        )
        op.execute(f"ALTER TABLE {child} ALTER COLUMN project_id SET NOT NULL")

    # RESTRICTIVE: as well as the organisation's policy, and never instead of it.
    op.execute(
        f"""
        CREATE POLICY reach ON projects AS RESTRICTIVE TO plimsoll_app USING (
            {REACH} = 'all'
            OR (access = 'ORGANIZATION'
                AND (COALESCE({REACH}, '') = '' OR {REACH} LIKE 'org:%'))
            OR id IN (
                SELECT m.project_id FROM project_members m
                WHERE m.user_id = CASE WHEN {REACH} ~ '^(org|guest):'
                                       THEN split_part({REACH}, ':', 2)::uuid END
            )
        )
        """  # noqa: S608
    )
    for table in [*WITH_A_PROJECT, *[child for child, _, _ in THROUGH_A_PARENT]]:
        op.execute(
            f"CREATE POLICY reach ON {table} AS RESTRICTIVE TO plimsoll_app USING ("  # noqa: S608
            f"{REACH} = 'all' OR project_id IN (SELECT id FROM projects))"
        )

    _force(True)


def downgrade() -> None:
    _force(False)
    # Older code knows of no closed project, and would show each to everybody.
    op.execute(
        """
        DO $$
        DECLARE closed text;
        BEGIN
            SELECT string_agg(project_key, ', ' ORDER BY project_key) INTO closed
            FROM projects WHERE access <> 'ORGANIZATION';
            IF closed IS NOT NULL THEN
                RAISE EXCEPTION 'Going back would open these projects to their whole '
                    'organisation: %. Open them first, or stay on this version.', closed;
            END IF;
        END $$
        """
    )
    for table in ["projects", *WITH_A_PROJECT, *[child for child, _, _ in THROUGH_A_PARENT]]:
        op.execute(f"DROP POLICY reach ON {table}")
    for child, _, _ in THROUGH_A_PARENT:
        op.execute(f"DROP TRIGGER project_of_parent ON {child}")
        op.execute(f"ALTER TABLE {child} DROP COLUMN project_id")
    op.execute("DROP FUNCTION project_of_parent()")
    op.execute("DROP POLICY tenant_isolation ON project_members")
    op.execute(
        "CREATE POLICY tenant_isolation ON project_members USING ("
        "  EXISTS (SELECT 1 FROM projects p WHERE p.id = project_members.project_id))"
    )
    op.execute("ALTER TABLE project_members DROP COLUMN organization_id")
    op.execute("DROP INDEX ix_project_members_user")
    op.execute("ALTER TABLE users DROP CONSTRAINT uq_users_org")
    op.execute("ALTER TABLE projects DROP CONSTRAINT uq_projects_org, DROP COLUMN access")
    _force(True)
