"""Any PostgreSQL will do.

Two things kept this off most managed services. TimescaleDB, which they do not
offer or offer without its retention policies; and a role with BYPASSRLS, which
some of them will not create. Neither was earning that. See ADR-0008.

`performance_metrics` becomes an ordinary table, in every deployment, so there is
one schema to reason about. A database that has the hypertable gets its rows
copied, under a lock: the time that takes grows with the table. Its retention is
kept as it was, including none at all.

The functions that look across organisations are let through by a policy that
names their role, and not by a role that ignores policies.

Revision ID: 0015_plain_postgres
Revises: 0014_hardening
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op

revision = "0015_plain_postgres"
down_revision = "0014_hardening"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"

# Every table a function owned by plimsoll_auth reads or clears. What it may do
# to each is decided by its grants; this only decides which rows it can see.
CROSS_ORGANISATION = [
    "organizations",
    "users",
    "identity_providers",
    "api_keys",
    "refresh_token_families",
    "refresh_token_history",
    "test_runs",
    "metric_receipts",
    "idempotency_keys",
    "performance_metrics",
]

FOR_EVER = "never"


def _scalar(statement: str, **parameters: object) -> object:
    return op.get_bind().execute(sa.text(statement), parameters).scalar()


def _is_hypertable() -> bool:
    if not _scalar("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'"):
        return False
    return bool(
        _scalar(
            "SELECT 1 FROM timescaledb_information.hypertables "
            "WHERE hypertable_name = 'performance_metrics'"
        )
    )


def _copy_out_of_timescale() -> None:
    op.execute("LOCK TABLE performance_metrics IN ACCESS EXCLUSIVE MODE")
    # FORCE binds the owner too, and it would copy the rows it can see: none.
    op.execute("ALTER TABLE performance_metrics NO FORCE ROW LEVEL SECURITY")
    op.execute("CREATE TABLE performance_metrics_plain (LIKE performance_metrics)")
    op.execute("INSERT INTO performance_metrics_plain SELECT * FROM performance_metrics")
    # Takes its chunks, its indexes and its retention job with it.
    op.execute("DROP TABLE performance_metrics")
    op.execute("ALTER TABLE performance_metrics_plain RENAME TO performance_metrics")
    op.execute("CREATE INDEX idx_metrics_run_time ON performance_metrics (run_id, time DESC)")
    op.execute(
        "CREATE UNIQUE INDEX metrics_one_row_per_window "
        "ON performance_metrics (run_id, entity_id, time)"
    )
    op.execute("ALTER TABLE performance_metrics ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE performance_metrics FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY tenant_isolation ON performance_metrics "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON performance_metrics TO plimsoll_app")


def upgrade() -> None:
    retention: object = os.environ.get("PLIMSOLL_METRICS_RETENTION") or "90 days"
    if _is_hypertable():
        # Whatever is in force now, and not the default: somebody who removed
        # the policy to keep everything must not find it gone in the morning.
        retention = _scalar(
            "SELECT config->>'drop_after' FROM timescaledb_information.jobs "
            "WHERE proc_name = 'policy_retention' AND hypertable_name = 'performance_metrics'"
        )
        _copy_out_of_timescale()
    elif retention == FOR_EVER:
        retention = None
    # Clearing finds rows by age alone.
    op.execute("CREATE INDEX ix_metrics_time ON performance_metrics (time)")

    for table in CROSS_ORGANISATION:
        # Inside one of its functions, and not for a member of the role: the
        # schema's owner is one, and FORCE is there to bind the owner.
        op.execute(
            f"CREATE POLICY cross_organisation ON {table} TO plimsoll_auth "
            f"USING (current_user = 'plimsoll_auth')"
        )

    # A function to itself, so that an operator changes one line as the owner, and
    # nothing that can sign in to serve traffic can shorten it.
    interval = _scalar(
        "SELECT quote_nullable(CAST(CAST(:value AS interval) AS text))", value=retention
    )
    op.execute(
        f"CREATE FUNCTION metrics_retention() RETURNS interval "
        f"LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$ SELECT {interval}::interval $$"
    )
    # Metrics belong to every organisation and age by the calendar, so this
    # cannot be done as one of them. A batch at a time, because one DELETE of a
    # month's rows would hold its locks, and its WAL, for as long as it took.
    op.execute(
        """
        CREATE FUNCTION maintenance_purge_metrics()
        RETURNS bigint
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH gone AS (
                DELETE FROM performance_metrics WHERE ctid = ANY (ARRAY(
                    SELECT ctid FROM performance_metrics
                    WHERE time < now() - public.metrics_retention() LIMIT 10000
                )) RETURNING 1
            )
            SELECT count(*) FROM gone
        $$
        """
    )
    op.execute("GRANT SELECT, DELETE ON performance_metrics TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_purge_metrics() OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_purge_metrics() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION maintenance_purge_metrics() TO plimsoll_app")


def downgrade() -> None:
    """The table stays ordinary, which earlier versions read and write just as
    well. What they lose is the clearing: it was TimescaleDB's job, and that is
    not put back."""
    op.execute("DROP FUNCTION IF EXISTS maintenance_purge_metrics()")
    op.execute("DROP FUNCTION IF EXISTS metrics_retention()")
    op.execute("REVOKE SELECT, DELETE ON performance_metrics FROM plimsoll_auth")
    for table in CROSS_ORGANISATION:
        op.execute(f"DROP POLICY IF EXISTS cross_organisation ON {table}")
    op.execute("DROP INDEX IF EXISTS ix_metrics_time")
