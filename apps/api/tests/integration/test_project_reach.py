"""A closed project, asked for by everybody and in every way there is.

What the database holds, whoever asks. What each role may do is in test_project_members.py.
"""

import asyncio
import json
import os
import re
import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from plimsoll_api.db.reach import EVERYTHING, NOTHING, Reach, person
from plimsoll_api.db.session import session_for_org, whole_organization
from plimsoll_api.main import app
from tests.integration.conftest import ADMIN, API_URL
from tests.integration.test_live_stream import _refusal, _watch
from tests.integration.test_run_execution import TERMINAL, _await_status, _short_test
from tests.integration.test_users_api import _drop_org, _make_org_with_one_admin

pytestmark = pytest.mark.integration

OWNER_URL = os.environ.get(
    "PLIMSOLL_TEST_MIGRATION_URL",
    "postgresql+psycopg://plimsoll_owner:plimsoll_owner_dev@localhost:5432/plimsoll",
)
GUARDED = {"project_id", "test_id", "run_id", "schedule_id", "repo_id", "version_id"}


def _as_owner(for_org: str, statement: str, **values: Any) -> None:
    engine = sa.create_engine(OWNER_URL)
    with engine.begin() as connection:
        connection.execute(
            sa.text("SELECT set_config('app.current_org_id', :org, true)"), {"org": for_org}
        )
        connection.execute(sa.text(statement), values)
    engine.dispose()


def _signed_in(email: str, password: str) -> httpx.Client:
    client = httpx.Client(base_url=API_URL, timeout=60)
    answer = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert answer.status_code == 200, answer.text
    client.headers["Authorization"] = f"Bearer {answer.json()['accessToken']}"
    return client


@dataclass
class Closed:
    org: str
    admin: httpx.Client
    project_id: str
    key: str
    test_id: str
    run_id: str
    schedule_id: str
    repo_id: str
    # An engineer without a membership, and one with.
    outsider: httpx.Client
    member: httpx.Client
    member_id: str
    ids: dict[str, str]

    def everything(self) -> set[str]:
        return {*self.ids.values(), self.key}


def _a_project_with_everything(admin: httpx.Client) -> dict[str, str]:
    """One of each thing that a route's address can name."""
    test_id = _short_test(admin, seconds=5)
    test = admin.get(f"/api/v1/tests/{test_id}").json()
    project_id = test["projectId"]
    pinned = f"/api/v1/script-repos/{test['plans'][0]['scriptRepoId']}/versions"
    version = admin.post(pinned, json={"ref": "main"})
    assert version.status_code == 201, version.text
    run_id = str(admin.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
    _await_status(admin, run_id, TERMINAL, timeout=300)
    schedule = admin.post(f"/api/v1/tests/{test_id}/schedules", json={"cron": "0 3 1 1 *"})
    assert schedule.status_code == 201, schedule.text
    return {
        "project_id": project_id,
        "test_id": test_id,
        "run_id": run_id,
        "schedule_id": str(schedule.json()["id"]),
        "repo_id": str(test["plans"][0]["scriptRepoId"]),
        "version_id": str(version.json()["id"]),
    }


@pytest.fixture(scope="module")
def closed() -> Iterator[Closed]:
    admin = _signed_in(**ADMIN)
    org = str(admin.get("/api/v1/auth/me").json()["organizationId"])
    ids = _a_project_with_everything(admin)
    project_id = ids["project_id"]
    people = []
    for _ in range(2):
        email = f"reach-{uuid.uuid4().hex[:8]}@example.com"
        invited = admin.post(
            "/api/v1/users",
            json={"email": email, "name": "Reach", "orgRole": "PERFORMANCE_ENGINEER"},
        ).json()
        people.append((invited["id"], _signed_in(email, invited["temporaryPassword"])))
    (_, outsider), (member_id, member) = people
    key = admin.get(f"/api/v1/projects/{project_id}").json()["projectKey"]
    _as_owner(
        org,
        "INSERT INTO project_members (organization_id, project_id, user_id, role) "
        "VALUES (:org, :project, :person, 'TESTER')",
        org=org,
        project=project_id,
        person=member_id,
    )
    _as_owner(org, "UPDATE projects SET access = 'MEMBERS' WHERE id = :id", id=project_id)
    try:
        yield Closed(
            org,
            admin,
            key=key,
            outsider=outsider,
            member=member,
            **{name: value for name, value in ids.items() if name != "version_id"},
            member_id=member_id,
            ids=ids,
        )
    finally:
        # Left closed, it would stop the migration from being taken back.
        _as_owner(org, "UPDATE projects SET access = 'ORGANIZATION' WHERE id = :id", id=project_id)
        admin.delete(f"/api/v1/schedules/{ids['schedule_id']}")
        for client in (admin, outsider, member):
            client.close()


def _routes(method: str) -> list[str]:
    # As the code has it: a server in production does not publish it.
    paths = app.openapi()["paths"]
    return sorted(
        path
        for path, item in paths.items()
        if method in item and GUARDED & set(re.findall(r"{(\w+)}", path))
    )


def _filled(path: str, closed: Closed) -> str:
    return re.sub(r"{(\w+)}", lambda found: closed.ids.get(found[1], str(uuid.uuid4())), path)


def test_every_read_of_a_closed_project_is_not_found(closed: Closed) -> None:
    """Every route there is, so that the next one is asked as well."""
    paths = _routes("get")
    assert len(paths) > 15
    for path in paths:
        # A file of the run has a name of its own in the path, or in the query.
        url = _filled(path, closed)
        answer = closed.outsider.get(url)
        assert answer.status_code == 404, (path, answer.status_code, answer.text[:200])
        assert closed.key not in answer.text
    # The same address is there for who may see it, so 404 was not a typing mistake.
    for path in (
        "projects/{project_id}",
        "tests/{test_id}",
        "runs/{run_id}",
        "runs/{run_id}/status",
    ):
        url = _filled(f"/api/v1/{path}", closed)
        for client in (closed.admin, closed.member):
            assert client.get(url).status_code == 200, url


def test_nothing_of_a_closed_project_can_be_changed_or_run(closed: Closed) -> None:
    for method in ("post", "put", "patch", "delete"):
        for path in _routes(method):
            answer = closed.outsider.request(
                method.upper(), _filled(path, closed), json={} if method != "delete" else None
            )
            # An empty body can be refused before anything is looked for.
            assert answer.status_code in (403, 404, 422), (method, path, answer.text[:200])
    # With a body that is right, and each of these does something for a member.
    for method, path, body in (
        ("PATCH", "projects/{project_id}", {"name": "Mine"}),
        ("DELETE", "projects/{project_id}", None),
        ("PATCH", "tests/{test_id}", {"version": 1, "name": "Mine"}),
        ("POST", "tests/{test_id}/runs", {"check": True}),
        ("POST", "tests/{test_id}/validate", {}),
        ("POST", "tests/{test_id}/copy", {"name": "Mine"}),
        ("PUT", "tests/{test_id}/baseline", {"runId": closed.run_id}),
        ("POST", "tests/{test_id}/schedules", {"cron": "0 3 1 1 *"}),
        ("PATCH", "schedules/{schedule_id}", {"enabled": False}),
        ("DELETE", "schedules/{schedule_id}", None),
        ("POST", "runs/{run_id}/stop", None),
        ("POST", "runs/{run_id}/cancel", None),
        ("PATCH", "script-repos/{repo_id}", {"name": "mine"}),
        ("POST", "script-repos/{repo_id}/verify", {}),
    ):
        answer = closed.outsider.request(method, _filled(f"/api/v1/{path}", closed), json=body)
        assert answer.status_code == 404, (method, path, answer.status_code, answer.text[:300])
    assert closed.admin.get(f"/api/v1/projects/{closed.project_id}").json()["name"] != "Mine"


def test_no_list_has_anything_of_it(closed: Closed) -> None:
    for path in ("projects", "runs"):
        theirs = closed.outsider.get(f"/api/v1/{path}?limit=200").text
        assert not [name for name in closed.everything() if name in theirs], path
        mine = closed.member.get(f"/api/v1/{path}?limit=200").text
        assert closed.project_id in mine, path


def test_comparing_with_a_run_that_cannot_be_seen_says_that_there_is_none(closed: Closed) -> None:
    test_id = _short_test(closed.outsider, seconds=5)
    mine = str(closed.outsider.post(f"/api/v1/tests/{test_id}/runs").json()["id"])
    _await_status(closed.outsider, mine, TERMINAL, timeout=300)
    path = f"/api/v1/runs/{mine}/comparison?with="
    assert closed.outsider.get(path + mine).status_code != 404
    assert closed.outsider.get(path + closed.run_id).status_code == 404
    # Nor can a test of theirs run the plan of its repository.
    plan = {"scriptRepoId": closed.repo_id, "virtualUsers": 1, "executionOrder": 1}
    version = closed.outsider.get(f"/api/v1/tests/{test_id}").json()["version"]
    changed = closed.outsider.patch(
        f"/api/v1/tests/{test_id}", json={"version": version, "plans": [plan]}
    )
    assert changed.status_code in (404, 422), changed.text


def test_an_answer_kept_for_somebody_else_is_not_given_out(closed: Closed) -> None:
    again = {"Idempotency-Key": uuid.uuid4().hex}
    path = f"/api/v1/tests/{closed.test_id}/runs"
    first = closed.member.post(path, headers=again)
    assert first.status_code == 201, first.text
    try:
        assert closed.member.post(path, headers=again).json()["id"] == first.json()["id"]
        assert closed.outsider.post(path, headers=again).status_code == 404
    finally:
        closed.member.post(f"/api/v1/runs/{first.json()['id']}/cancel")


def test_what_cannot_be_seen_is_still_counted(closed: Closed) -> None:
    """Two people ask for the last three users, one of them in a closed project."""
    policy = "/api/v1/target-policy"
    kept = closed.admin.get(policy).json()
    open_test = _short_test(closed.outsider, seconds=30, users=2)
    before = {"allowlist": kept["allowlist"], "maxVirtualUsers": kept.get("maxVirtualUsers")}
    closed.admin.post("/api/v1/runs/cancel-all")
    closed.admin.put(policy, json={**before, "maxVirtualUsers": 3})
    asked = ((closed.member, closed.test_id), (closed.outsider, open_test))
    try:
        with ThreadPoolExecutor(2) as at_once:
            answers = list(at_once.map(lambda it: it[0].post(f"/api/v1/tests/{it[1]}/runs"), asked))
        assert sorted(a.status_code for a in answers) == [201, 422], [a.text for a in answers]
        # Whichever came first, somebody who comes later is told how many and not whose.
        closed.admin.post("/api/v1/runs/cancel-all")
        assert closed.member.post(f"/api/v1/tests/{closed.test_id}/runs").status_code == 201
        refused = closed.outsider.post(f"/api/v1/tests/{open_test}/runs")
        assert refused.status_code == 422 and "2 are running" in refused.text, refused.text
        assert not [name for name in closed.everything() if name in refused.text]
    finally:
        closed.admin.post("/api/v1/runs/cancel-all")
        closed.admin.put(policy, json=before)


def _bearer(client: httpx.Client) -> str:
    return client.headers["Authorization"].removeprefix("Bearer ")


def test_somebody_who_is_removed_stops_watching(closed: Closed) -> None:
    run_id = str(closed.member.post(f"/api/v1/tests/{closed.test_id}/runs").json()["id"])

    async def watch() -> int | None:
        assert await _refusal(run_id, _bearer(closed.outsider)) == 4404
        async with _watch(run_id, _bearer(closed.member)) as socket:
            assert json.loads(await asyncio.wait_for(socket.recv(), 10))["runId"] == run_id
            await asyncio.to_thread(
                _as_owner,
                closed.org,
                "DELETE FROM project_members WHERE project_id = :p AND user_id = :u",
                p=closed.project_id,
                u=closed.member_id,
            )
            async with asyncio.timeout(5):
                await socket.wait_closed()
            return socket.close_code

    try:
        assert asyncio.run(watch()) == 4404
        # And by the next request, not when their token runs out.
        assert closed.member.get(f"/api/v1/runs/{run_id}").status_code == 404
    finally:
        _as_owner(
            closed.org,
            "INSERT INTO project_members (organization_id, project_id, user_id, role) "
            "VALUES (:org, :p, :u, 'TESTER') ON CONFLICT DO NOTHING",
            org=closed.org,
            p=closed.project_id,
            u=closed.member_id,
        )
        closed.admin.post(f"/api/v1/runs/{run_id}/cancel")


OF_A_PROJECT = (
    "performance_tests",
    "script_repos",
    "test_runs",
    "project_run_counters",
    "performance_test_plans",
    "schedules",
    "script_versions",
    "run_generators",
    "run_timelines",
)


async def test_the_database_says_so_by_itself(closed: Closed) -> None:
    """Without the API in between, and for each way of saying who is asking."""

    async def seen(reach: Reach, table: str) -> int:
        column = "id" if table == "projects" else "project_id"
        async with session_for_org(uuid.UUID(closed.org), reach) as session:
            found = await session.scalar(
                sa.text(f"SELECT count(*) FROM {table} WHERE {column} = :id"),  # noqa: S608
                {"id": closed.project_id},
            )
        return int(found or 0)

    member, stranger = uuid.UUID(closed.member_id), uuid.uuid4()
    for table in ("projects", *OF_A_PROJECT):
        for reach in (EVERYTHING, person(member), Reach(f"guest:{member}")):
            assert await seen(reach, table) > 0, (table, reach)
        # The empty one is a session that forgot to say.
        for reach in (NOTHING, person(stranger), Reach(f"guest:{stranger}"), Reach(""), Reach("x")):
            assert await seen(reach, table) == 0, (table, reach)


async def test_an_open_project_is_seen_by_all_but_a_guest(closed: Closed) -> None:
    async def projects(reach: Reach) -> int:
        async with session_for_org(uuid.UUID(closed.org), reach) as session:
            return int(await session.scalar(sa.text("SELECT count(*) FROM projects")) or 0)

    every = await projects(EVERYTHING)
    assert await projects(person(uuid.uuid4())) == every - 1
    assert await projects(Reach("")) == every - 1
    assert await projects(Reach(f"guest:{closed.member_id}")) == 1
    assert await projects(NOTHING) == 0


async def test_seeing_everything_ends_where_it_was_asked_for(closed: Closed) -> None:
    async with session_for_org(uuid.UUID(closed.org), person(uuid.uuid4())) as session:
        count = sa.text("SELECT count(*) FROM projects WHERE id = :id")
        with pytest.raises(LookupError):
            async with whole_organization(session):
                assert await session.scalar(count, {"id": closed.project_id}) == 1
                raise LookupError
        assert await session.scalar(count, {"id": closed.project_id}) == 0


async def test_a_member_is_of_the_project_s_own_organisation(closed: Closed) -> None:
    """A foreign key looks past row-level security, so it has to name the organisation."""
    elsewhere, somebody = _make_org_with_one_admin()
    try:
        with pytest.raises(DBAPIError, match="fk_members_user_org"):
            async with session_for_org(uuid.UUID(closed.org), EVERYTHING) as session:
                await session.execute(
                    sa.text(
                        "INSERT INTO project_members "
                        "  (organization_id, project_id, user_id, role) "
                        "VALUES (:org, :project, :person, 'VIEWER')"
                    ),
                    {"org": closed.org, "project": closed.project_id, "person": somebody},
                )
    finally:
        _drop_org(elsewhere)


def test_every_table_is_under_the_rule_or_says_why_not() -> None:
    """A new table is on neither list, and this fails until somebody has decided."""
    only_administrators_and_the_worker = {
        "api_keys",
        "audit_logs",
        "notification_channels",
        "notifications",
        "result_destinations",
        "result_exports",
        "webhook_deliveries",
        "webhook_subscriptions",
        "identity_providers",
    }
    of_the_organisation = {
        "generator_pools",
        "group_roles",
        "idempotency_keys",
        "organizations",
        "project_members",
        "refresh_token_families",
        "refresh_token_history",
        "target_policies",
        "user_groups",
        "user_identities",
        "users",
        "alembic_version",
    }
    # Too many rows for a column more. Read only for a run that was found first.
    behind_a_run = {"performance_metrics", "metric_receipts"}
    engine = sa.create_engine(OWNER_URL)
    with engine.connect() as connection:
        tables = set(
            connection.scalars(
                sa.text(
                    "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace "
                    "AND relkind IN ('r', 'p') AND NOT relispartition"
                )
            )
        )
        ruled = set(
            connection.scalars(
                sa.text("SELECT tablename FROM pg_policies WHERE policyname='reach'")
            )
        )
    engine.dispose()
    assert tables - ruled == only_administrators_and_the_worker | of_the_organisation | behind_a_run
