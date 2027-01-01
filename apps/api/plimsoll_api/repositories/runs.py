"""Runs, and the generators allocated to them.

Every status change is a conditional update returning the row it changed. A
caller that gets None lost a race -- to another worker, or to a stop that
arrived first -- and must not assume its transition happened.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.db.session import whole_organization
from plimsoll_contracts.agent import GeneratorHealth

_COLUMNS = (
    "id, project_id, performance_test_id, run_number, status, trigger_source, "
    "started_at, ended_at, initiated_by, configuration_snapshot, summary, "
    "sla_result, degraded, created_at, status_changed_at "
)
_SELECT = "SELECT " + _COLUMNS
_RETURNING = "RETURNING " + _COLUMNS
# With what each is called now, for a list that is of more than one.
_NAMES = (
    ", (SELECT name FROM performance_tests t WHERE t.id = performance_test_id) AS test_name, "
    "(SELECT name FROM projects p WHERE p.id = test_runs.project_id) AS project_name "
)
_NAMED = _SELECT + _NAMES


async def next_run_number(session: AsyncSession, project_id: uuid.UUID) -> int:
    """The UPDATE takes the counter row's lock, so two concurrent starts
    serialise here rather than racing UNIQUE (project_id, run_number). A
    rolled-back creation gives its number back, which a sequence would not.

    The column holds the number to hand out next, defaulting to 1, so the
    statement consumes it and returns what it consumed rather than the new
    value it left behind.
    """
    await session.execute(
        sa.text(
            "INSERT INTO project_run_counters (project_id, organization_id) "
            "SELECT id, organization_id FROM projects WHERE id = :project "
            "ON CONFLICT (project_id) DO NOTHING"
        ),
        {"project": project_id},
    )
    number: int | None = await session.scalar(
        sa.text(
            "UPDATE project_run_counters SET next_run_number = next_run_number + 1 "
            "WHERE project_id = :project RETURNING next_run_number - 1"
        ),
        {"project": project_id},
    )
    if number is None:
        raise RuntimeError("The project has no run counter row.")
    return number


async def insert(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    project_id: uuid.UUID,
    test_id: uuid.UUID,
    run_number: int,
    initiated_by: uuid.UUID | None,
    trigger_source: str,
    snapshot: dict[str, Any],
    schedule_id: uuid.UUID | None = None,
    scheduled_for: datetime | None = None,
) -> sa.Row[Any]:
    return (
        await session.execute(
            sa.text(
                "INSERT INTO test_runs "
                "(id, organization_id, project_id, performance_test_id, run_number, status, "
                " trigger_source, initiated_by, schedule_id, scheduled_for, "
                " configuration_snapshot) "
                "VALUES (:id, :org, :project, :test, :number, 'QUEUED', :trigger, :by, "
                "        CAST(:schedule AS uuid), CAST(:due AS timestamptz), "
                "        CAST(:snapshot AS jsonb)) " + _RETURNING
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "project": project_id,
                "test": test_id,
                "number": run_number,
                "trigger": trigger_source,
                "by": initiated_by,
                "schedule": schedule_id,
                "due": scheduled_for,
                "snapshot": json.dumps(snapshot),
            },
        )
    ).one()


async def get(session: AsyncSession, run_id: uuid.UUID) -> sa.Row[Any] | None:
    return (
        await session.execute(sa.text(_SELECT + "FROM test_runs WHERE id = :id"), {"id": run_id})
    ).first()


async def active(session: AsyncSession, user_id: uuid.UUID | None) -> list[sa.Row[Any]]:
    """With what decides whether this person may stop each: the project, and their role."""
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT r.id, p.access, m.role FROM test_runs r "
                    "JOIN projects p ON p.id = r.project_id "
                    "LEFT JOIN project_roles m ON m.project_id = p.id AND m.user_id = :user "
                    "WHERE r.status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED') "
                    "ORDER BY r.created_at, r.id"
                ),
                {"user": user_id},
            )
        ).all()
    )


async def count_active(session: AsyncSession) -> int:
    """Of the whole organisation, whoever asks."""
    async with whole_organization(session):
        return int(
            await session.scalar(
                sa.text(
                    "SELECT count(*) FROM test_runs "
                    "WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')"
                )
            )
            or 0
        )


async def list_page_for_project(
    session: AsyncSession,
    project_id: uuid.UUID,
    *,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
) -> list[sa.Row[Any]]:
    parameters: dict[str, Any] = {"limit": limit, "project": project_id}
    if after is None:
        statement = sa.text(
            _NAMED + "FROM test_runs WHERE project_id = :project "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
    else:
        statement = sa.text(
            _NAMED + "FROM test_runs WHERE project_id = :project "
            "  AND (created_at, id) < (:after_at, :after_id) "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
        parameters["after_at"], parameters["after_id"] = after
    return list((await session.execute(statement, parameters)).all())


async def list_page_for_org(
    session: AsyncSession,
    *,
    limit: int,
    after: tuple[datetime, uuid.UUID] | None,
) -> list[sa.Row[Any]]:
    """Every run in the organisation, newest first.

    No project filter: row-level security is what confines this to one
    organisation, and adding a WHERE clause here would imply otherwise.
    """
    parameters: dict[str, Any] = {"limit": limit}
    if after is None:
        statement = sa.text(
            _NAMED + "FROM test_runs ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
    else:
        statement = sa.text(
            _NAMED + "FROM test_runs WHERE (created_at, id) < (:after_at, :after_id) "
            "ORDER BY created_at DESC, id DESC LIMIT :limit"
        )
        parameters["after_at"], parameters["after_id"] = after
    return list((await session.execute(statement, parameters)).all())


async def transition(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    expected: list[str],
    to: str,
    started: bool = False,
    ended: bool = False,
    summary: dict[str, Any] | None = None,
) -> sa.Row[Any] | None:
    """None means the run was not in `expected` -- someone else moved it.

    One that is asked to be what it is keeps the time at which it became that. A limit on a
    status counts from there, and trying again must not put it off for ever.
    """
    return (
        await session.execute(
            sa.text(
                "UPDATE test_runs SET status = CAST(:to AS varchar), status_changed_at = "  # noqa: S608
                "CASE WHEN status = CAST(:to AS varchar) THEN status_changed_at ELSE now() END"
                + (", started_at = COALESCE(started_at, now())" if started else "")
                + (", ended_at = now()" if ended else "")
                + (
                    ", summary = COALESCE(summary, '{}'::jsonb) || CAST(:summary AS jsonb)"
                    if summary is not None
                    else ""
                )
                + " WHERE id = :id AND status = ANY(:expected) "
                + _RETURNING
            ),
            {
                "id": run_id,
                "to": to,
                "expected": expected,
                **({} if summary is None else {"summary": json.dumps(summary)}),
            },
        )
    ).first()


async def mark_degraded(session: AsyncSession, run_id: uuid.UUID) -> None:
    await session.execute(
        sa.text("UPDATE test_runs SET degraded = TRUE WHERE id = :id"), {"id": run_id}
    )


async def set_summary(session: AsyncSession, run_id: uuid.UUID, summary: dict[str, Any]) -> None:
    await session.execute(
        sa.text("UPDATE test_runs SET summary = CAST(:summary AS jsonb) WHERE id = :id"),
        {"id": run_id, "summary": json.dumps(summary)},
    )


async def insert_generators(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    run_id: uuid.UUID,
    pool_id: uuid.UUID,
    allocation: list[int],
) -> None:
    """Written once, before anything is provisioned. The rows are what make
    provisioning idempotent: one row per ordinal, and an ordinal that already
    carries an external_ref is never provisioned again."""
    for ordinal, users in enumerate(allocation):
        await session.execute(
            sa.text(
                "INSERT INTO run_generators "
                "(id, organization_id, run_id, pool_id, ordinal, assigned_users, status) "
                "VALUES (:id, :org, :run, :pool, :ordinal, :users, 'PENDING') "
                "ON CONFLICT (run_id, ordinal) DO NOTHING"
            ),
            {
                "id": uuid.uuid4(),
                "org": org_id,
                "run": run_id,
                "pool": pool_id,
                "ordinal": ordinal,
                "users": users,
            },
        )


async def generators_for(session: AsyncSession, run_id: uuid.UUID) -> list[sa.Row[Any]]:
    return list(
        (
            await session.execute(
                sa.text(
                    "SELECT id, ordinal, external_ref, assigned_users, status, "
                    "       last_heartbeat, started_at, ended_at, detail, "
                    "       samples_measured, health "
                    "FROM run_generators WHERE run_id = :run ORDER BY ordinal"
                ),
                {"run": run_id},
            )
        ).all()
    )


async def attach_external_ref(
    session: AsyncSession, run_id: uuid.UUID, ordinal: int, external_ref: str
) -> None:
    """Record the container, and only ever move its status forwards.

    The generator inside is already running by the time this is written, and may
    have said it is ready. It says so once: taking it back to PROVISIONED leaves
    the run waiting for a word that has already been given.
    """
    await session.execute(
        sa.text(
            "UPDATE run_generators SET external_ref = :ref, "
            "  status = CASE WHEN status = 'PENDING' THEN 'PROVISIONED' ELSE status END "
            "WHERE run_id = :run AND ordinal = :ordinal AND external_ref IS NULL"
        ),
        {"run": run_id, "ordinal": ordinal, "ref": external_ref},
    )


async def set_generator_status(
    session: AsyncSession,
    run_id: uuid.UUID,
    ordinal: int,
    status: str,
    *,
    heartbeat: bool = False,
) -> None:
    await session.execute(
        sa.text(
            "UPDATE run_generators SET status = :status"  # noqa: S608
            + (", last_heartbeat = now()" if heartbeat else "")
            + " WHERE run_id = :run AND ordinal = :ordinal"
        ),
        {"run": run_id, "ordinal": ordinal, "status": status},
    )


async def report_from_agent(
    session: AsyncSession,
    run_id: uuid.UUID,
    ordinal: int,
    status: str,
    detail: str | None = None,
    samples: int | None = None,
    health: GeneratorHealth | None = None,
) -> bool:
    """What the generator says about itself, which cannot raise the dead.

    A generator given up on has been counted as lost capacity. If it turns out
    to be alive it is told to stop, not quietly counted back in.
    """
    row = (
        await session.execute(
            sa.text(
                "UPDATE run_generators SET status = :status, last_heartbeat = now(), "
                "  detail = COALESCE(:detail, detail), "
                "  samples_measured = COALESCE(CAST(:samples AS bigint), samples_measured), "
                "  health = COALESCE(CAST(:health AS jsonb), health) "
                "WHERE run_id = :run AND ordinal = :ordinal "
                "  AND status NOT IN ('COMPLETED', 'FAILED', 'LOST') RETURNING id"
            ),
            {
                "run": run_id,
                "ordinal": ordinal,
                "status": status,
                "detail": detail,
                "samples": samples,
                "health": health.model_dump_json() if health else None,
            },
        )
    ).first()
    return row is not None


async def register_generator(session: AsyncSession, run_id: uuid.UUID, ordinal: int) -> None:
    """An agent registers again whenever its connection does. That says it is
    alive; it does not take a running generator back to the beginning."""
    await session.execute(
        sa.text(
            "UPDATE run_generators SET last_heartbeat = now(), "
            "  status = CASE WHEN status IN ('PENDING', 'PROVISIONED') "
            "                THEN 'REGISTERED' ELSE status END "
            "WHERE run_id = :run AND ordinal = :ordinal"
        ),
        {"run": run_id, "ordinal": ordinal},
    )


async def conclude(
    session: AsyncSession,
    run_id: uuid.UUID,
    *,
    expected: list[str],
    to: str,
    summary: dict[str, Any],
    sla_result: str | None = None,
    degraded: bool = False,
) -> sa.Row[Any] | None:
    """The ending and what it means, in one statement.

    A pipeline polls the status and reads the verdict the moment the run is
    over. Written separately there is a moment when a finished run has no
    verdict, and a worker that dies in it leaves the run that way for good.
    """
    return (
        await session.execute(
            sa.text(
                "UPDATE test_runs SET status = :to, status_changed_at = now(), "  # noqa: S608
                "  ended_at = now(), sla_result = :sla, degraded = degraded OR :degraded, "
                "  summary = COALESCE(summary, '{}'::jsonb) || CAST(:summary AS jsonb) "
                "WHERE id = :id AND status = ANY(:expected) " + _RETURNING
            ),
            {
                "id": run_id,
                "to": to,
                "expected": expected,
                "sla": sla_result,
                "degraded": degraded,
                "summary": json.dumps(summary),
            },
        )
    ).first()


async def unfinished(session: AsyncSession) -> list[sa.Row[Any]]:
    """Across every organisation, through a function that returns two
    identifiers and nothing else."""
    return list(
        (
            await session.execute(
                sa.text("SELECT run_id, organization_id FROM maintenance_unfinished_runs()")
            )
        ).all()
    )


async def touch_heartbeat(session: AsyncSession, run_id: uuid.UUID, ordinal: int) -> None:
    await session.execute(
        sa.text(
            "UPDATE run_generators SET last_heartbeat = now() "
            "WHERE run_id = :run AND ordinal = :ordinal"
        ),
        {"run": run_id, "ordinal": ordinal},
    )


async def record_bundle_digest(session: AsyncSession, run_id: uuid.UUID, digest: str) -> None:
    """Part of what the run is pinned to: the exact bytes every generator ran.

    It belongs beside the commit SHAs for the same reason they do -- a run that
    cannot say what it executed cannot be reproduced.
    """
    await session.execute(
        sa.text(
            "UPDATE test_runs "
            "SET configuration_snapshot = jsonb_set("
            "  configuration_snapshot, '{bundleSha256}', to_jsonb(CAST(:digest AS text))) "
            "WHERE id = :id"
        ),
        {"id": run_id, "digest": digest},
    )
