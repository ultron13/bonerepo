"""What a commit is to be told about the runs of it."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

# GitHub takes 255 characters, and it is the name a branch rule asks for.
CONTEXT_LENGTH = 200


async def queue(
    session: AsyncSession, *, run_id: uuid.UUID, script_repo_id: uuid.UUID, commit_sha: str
) -> None:
    """In the transaction that makes the run. Nothing, for a repository that asked for
    nothing. The name is settled here: a test renamed meanwhile would leave the old one
    waiting for ever."""
    await session.execute(
        sa.text(
            "INSERT INTO run_verdicts "
            "  (run_id, organization_id, script_repo_id, commit_sha, context) "
            "SELECT r.id, r.organization_id, s.id, :sha, "
            "  left('plimsoll/' || p.project_key || '/' "
            "       || regexp_replace(t.name, '\\s+', ' ', 'g'), :length) "
            "FROM test_runs r JOIN performance_tests t ON t.id = r.performance_test_id "
            "JOIN projects p ON p.id = r.project_id "
            "JOIN script_repos s ON s.id = :repo AND s.verdict_credential_id IS NOT NULL "
            "WHERE r.id = :run"
        ),
        {"run": run_id, "repo": script_repo_id, "sha": commit_sha, "length": CONTEXT_LENGTH},
    )


async def claim(session: AsyncSession, *, limit: int, attempts: int) -> list[sa.Row[Any]]:
    """Across every organisation, through a function that returns names and no more."""
    return list(
        (
            await session.execute(
                sa.text("SELECT * FROM maintenance_claim_verdicts(:limit, :attempts)"),
                {"limit": limit, "attempts": attempts},
            )
        ).all()
    )


async def to_tell(session: AsyncSession, run_id: uuid.UUID) -> sa.Row[Any] | None:
    """`superseded`: a later run of the same test has this commit's last word."""
    return (
        await session.execute(
            sa.text(
                "SELECT v.commit_sha, v.context, v.script_repo_id, s.repo_url, "
                "  s.verdict_credential_id, s.project_id AS repo_project_id, "
                "  r.id, r.run_number, r.status, r.summary, "
                "  r.sla_result, r.degraded, r.ended_at, "
                "  EXISTS (SELECT FROM run_verdicts o JOIN test_runs n ON n.id = o.run_id "
                "    WHERE o.script_repo_id = v.script_repo_id AND o.commit_sha = v.commit_sha "
                "      AND o.context = v.context AND n.project_id = r.project_id "
                "      AND n.run_number > r.run_number) AS superseded "
                "FROM run_verdicts v JOIN test_runs r ON r.id = v.run_id "
                "JOIN script_repos s ON s.id = v.script_repo_id WHERE v.run_id = :run"
            ),
            {"run": run_id},
        )
    ).first()


async def announced(session: AsyncSession, run_id: uuid.UUID) -> None:
    """It is known to go on. What comes next may be said at once."""
    await session.execute(
        sa.text("UPDATE run_verdicts SET announced = TRUE, due_at = now() WHERE run_id = :run"),
        {"run": run_id},
    )


async def finish(session: AsyncSession, run_id: uuid.UUID) -> None:
    await session.execute(
        sa.text("UPDATE run_verdicts SET finished = TRUE WHERE run_id = :run"), {"run": run_id}
    )


async def record(session: AsyncSession, script_repo_id: uuid.UUID, error: str | None) -> None:
    await session.execute(
        sa.text(
            "UPDATE script_repos SET verdict_error = :error, "
            "  verdict_sent_at = CASE WHEN CAST(:error AS text) IS NULL THEN now() "
            "                    ELSE verdict_sent_at END WHERE id = :id"
        ),
        {"id": script_repo_id, "error": error},
    )
