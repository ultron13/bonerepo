"""A run that sent less than it was asked for, read from what is stored of it."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import runs
from plimsoll_worker.__main__ import Orchestrator

from .test_timelines import Made, _begin, made  # noqa: F401 - a fixture

pytestmark = pytest.mark.integration


async def _said(of: Made) -> str:
    async with session_for_org(of.org, EVERYTHING) as session:
        run: Any = await runs.get(session, of.run)
        return await Orchestrator()._less_load(
            session, run, await runs.generators_for(session, of.run)
        )


def _generator(of: Made, users: int, *, loaded: float | None = 601) -> None:
    """One of `users`, for a test of ten minutes that began when its first window did."""
    of.do(
        "INSERT INTO generator_pools (id, organization_id, name, runtime, config, "
        "  max_generators, max_vus_per_generator) "
        "VALUES (:run, :org, 'p', 'docker', '{}', 1, 100)"
    )
    of.do(
        "UPDATE test_runs SET started_at = (SELECT min(time) FROM performance_metrics "
        "  WHERE run_id = :run) WHERE id = :run"
    )
    of.do(
        "INSERT INTO run_generators (id, organization_id, project_id, run_id, pool_id, ordinal, "
        "  assigned_users, status, last_heartbeat, health) "
        "SELECT gen_random_uuid(), :org, project_id, :run, :run, 0, :users, 'COMPLETED', "
        "  started_at + interval '60 seconds', "
        "  jsonb_build_object('loaded_seconds', CAST(:loaded AS float8)) "
        "FROM test_runs WHERE id = :run",
        users=users,
        loaded=loaded,
    )


def _leave(of: Made, users: int, *, after: int) -> None:
    of.do(
        "UPDATE performance_metrics SET tags = tags || "
        "  jsonb_build_object('users', jsonb_build_object('0', CAST(:users AS int))) "
        "WHERE run_id = :run AND time >= (SELECT min(time) FROM performance_metrics "
        "  WHERE run_id = :run) + make_interval(secs => :after)",
        users=users,
        after=after,
    )


@pytest.fixture
def ran(made: Made) -> Any:  # noqa: F811
    first = _begin(1800)
    made.windows(first, first + timedelta(seconds=595), 2)
    yield made
    made.do("DELETE FROM run_generators WHERE run_id = :run")
    made.do("DELETE FROM generator_pools WHERE id = :run")


async def test_all_of_them_until_the_end(ran: Made) -> None:
    _generator(ran, 10)
    assert await _said(ran) == ""


async def test_users_who_leave_on_the_way(ran: Made) -> None:
    """As with one that stops at an error: fewer and fewer, and an engine that goes on."""
    _generator(ran, 10)
    _leave(ran, 3, after=300)
    said = await _said(ran)
    assert "generator 0 had 3 of its 10 at the fewest, and too few for 295 of 595 seconds" in said


@pytest.mark.parametrize(("given", "missed"), [(12, False), (13, True)])
async def test_users_who_never_came(ran: Made, given: int, missed: bool) -> None:
    """Ten were there throughout. Two may have been rounded away by a plan that shares its
    users out between groups."""
    _generator(ran, given)
    assert ("fewer users" in await _said(ran)) is missed


async def test_the_last_moments_are_not_held_against_it(ran: Made) -> None:
    _generator(ran, 10)
    _leave(ran, 1, after=595)
    assert await _said(ran) == ""


async def test_an_older_generator_is_known_by_its_last_word(ran: Made) -> None:
    _generator(ran, 10, loaded=None)
    assert "generator 0 after 60 seconds" in await _said(ran)


async def test_one_that_was_stopped_because_its_target_was_down_says_so_itself(ran: Made) -> None:
    _generator(ran, 10, loaded=60)
    ran.do("""UPDATE test_runs SET summary = '{"stoppedEarly": {"seconds": 30}}' WHERE id = :run""")
    assert await _said(ran) == ""
