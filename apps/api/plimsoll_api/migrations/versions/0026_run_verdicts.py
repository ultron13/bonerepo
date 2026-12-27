"""The result of a run, on the commit that it ran.

A repository says with which token. A row is one run's word on its way there, kept here
and not in a queue: a worker that dies or a server that is away costs time, and no pull
request is left waiting for a word that was dropped.

Revision ID: 0026_run_verdicts
Revises: 0025_run_timelines
"""

from __future__ import annotations

from alembic import op

revision = "0026_run_verdicts"
down_revision = "0025_run_timelines"
branch_labels = None
depends_on = None

ORG_PREDICATE = "organization_id = NULLIF(current_setting('app.current_org_id', true), '')::uuid"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE script_repos "
        "ADD COLUMN verdict_credential_id UUID REFERENCES credentials (id), "
        "ADD COLUMN verdict_error TEXT, ADD COLUMN verdict_sent_at TIMESTAMPTZ"
    )
    op.execute(
        "CREATE INDEX ix_script_repos_verdict_credential ON script_repos (verdict_credential_id)"
    )
    op.execute(
        """
        CREATE TABLE run_verdicts (
            run_id           UUID PRIMARY KEY REFERENCES test_runs (id) ON DELETE CASCADE,
            organization_id  UUID NOT NULL,
            script_repo_id   UUID NOT NULL REFERENCES script_repos (id) ON DELETE CASCADE,
            commit_sha       VARCHAR(64) NOT NULL,
            context          VARCHAR(255) NOT NULL,
            announced        BOOLEAN NOT NULL DEFAULT FALSE,
            ended            BOOLEAN NOT NULL DEFAULT FALSE,
            finished         BOOLEAN NOT NULL DEFAULT FALSE,
            attempts         INT NOT NULL DEFAULT 0,
            due_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
            created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_run_verdicts_due ON run_verdicts (due_at) WHERE NOT finished")
    op.execute(
        "CREATE INDEX ix_run_verdicts_commit ON run_verdicts (script_repo_id, commit_sha, context)"
    )
    op.execute("ALTER TABLE run_verdicts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE run_verdicts FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON run_verdicts "
        f"USING ({ORG_PREDICATE}) WITH CHECK ({ORG_PREDICATE})"
    )
    op.execute(
        "CREATE POLICY cross_organisation ON run_verdicts TO plimsoll_auth "
        "USING (current_user = 'plimsoll_auth')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON run_verdicts TO plimsoll_app")

    # What to say next, for every organisation at once, which no one of them can ask. It
    # takes what it returns, so another worker does not say the same, and what a dead one
    # took comes round again.
    #
    # Each run has two things to say: that it goes on, and how it ended. Not having been
    # able to say the first never counts against the second.
    op.execute(
        """
        CREATE FUNCTION maintenance_claim_verdicts(p_limit int, p_attempts int)
        RETURNS TABLE (run_id uuid, organization_id uuid, attempts int)
        LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
            WITH due AS MATERIALIZED (
                SELECT v.run_id, r.ended_at IS NOT NULL AS over,
                       CASE WHEN r.ended_at IS NOT NULL AND NOT v.ended THEN 1
                            ELSE v.attempts + 1 END AS attempt
                FROM run_verdicts v JOIN test_runs r ON r.id = v.run_id
                WHERE NOT v.finished AND v.due_at <= now()
                  AND CASE WHEN r.ended_at IS NULL THEN NOT v.announced AND v.attempts < p_attempts
                           ELSE NOT v.ended OR v.attempts < p_attempts END
                ORDER BY v.due_at LIMIT p_limit
                FOR UPDATE OF v SKIP LOCKED
            )
            UPDATE run_verdicts v
            SET ended = due.over, attempts = due.attempt,
                due_at = now() + INTERVAL '1 minute'
                    * CASE WHEN due.over THEN due.attempt * due.attempt ELSE 1 END
            FROM due WHERE v.run_id = due.run_id
            RETURNING v.run_id, v.organization_id, v.attempts
        $$
        """
    )
    op.execute("GRANT SELECT, UPDATE ON run_verdicts TO plimsoll_auth")
    op.execute("GRANT CREATE ON SCHEMA public TO plimsoll_auth")
    op.execute("ALTER FUNCTION maintenance_claim_verdicts(int, int) OWNER TO plimsoll_auth")
    op.execute("REVOKE CREATE ON SCHEMA public FROM plimsoll_auth")
    op.execute("REVOKE EXECUTE ON FUNCTION maintenance_claim_verdicts(int, int) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION maintenance_claim_verdicts(int, int) TO plimsoll_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS maintenance_claim_verdicts(int, int)")
    op.execute("DROP TABLE IF EXISTS run_verdicts")
    op.execute(
        "ALTER TABLE script_repos DROP COLUMN verdict_credential_id, "
        "DROP COLUMN verdict_error, DROP COLUMN verdict_sent_at"
    )
