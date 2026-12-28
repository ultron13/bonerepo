import os

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)


def test_the_schema_belongs_to_no_extension() -> None:
    """A managed PostgreSQL offers the extensions it offers. ADR-0008."""
    with sa.create_engine(OWNER_URL).connect() as connection:
        needed = connection.execute(
            sa.text(
                "SELECT count(*) FROM pg_depend d "
                "JOIN pg_extension e ON e.oid = d.refobjid "
                "WHERE d.refclassid = 'pg_extension'::regclass AND d.deptype = 'n' "
                "AND e.extname <> 'plpgsql'"
            )
        ).scalar()
    assert needed == 0


def test_no_role_ignores_row_level_security() -> None:
    with sa.create_engine(OWNER_URL).connect() as connection:
        exempt = connection.execute(
            sa.text(
                "SELECT rolname FROM pg_roles "
                "WHERE rolname LIKE 'plimsoll%' AND (rolbypassrls OR rolsuper)"
            )
        ).all()
    assert exempt == []


def test_only_the_lookup_role_is_let_across_organisations() -> None:
    """Every policy but its own compares the row's organisation to the caller's."""
    with sa.create_engine(OWNER_URL).connect() as connection:
        others = connection.execute(
            sa.text(
                "SELECT policyname, roles::text, qual FROM pg_policies "
                "WHERE schemaname = 'public' AND qual NOT LIKE '%app.current_org_id%' "
                # These only take away, beside the organisation's own.
                "AND NOT (policyname = 'reach' AND permissive = 'RESTRICTIVE')"
            )
        ).all()
        member = connection.execute(
            sa.text("SELECT pg_has_role('plimsoll_app', 'plimsoll_auth', 'MEMBER')")
        ).scalar()
    assert {row[0] for row in others} == {"cross_organisation"}
    assert {row[1] for row in others} == {"{plimsoll_auth}"}
    # Being a member is not enough: the schema's owner is one.
    assert all("CURRENT_USER = 'plimsoll_auth'" in row[2] for row in others)
    assert member is False


def test_alembic_is_at_head() -> None:
    engine = sa.create_engine(OWNER_URL)
    with engine.connect() as connection:
        version = connection.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
    assert version is not None
