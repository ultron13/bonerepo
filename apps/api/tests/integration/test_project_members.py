"""Who may do what in a project, for each role and each way of being there."""

import asyncio
import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from plimsoll_api.security.permissions import Permission
from plimsoll_api.security.roles import PROJECT_ROLE_PERMISSIONS
from tests.integration.conftest import ADMIN
from tests.integration.test_api_keys import _as_key
from tests.integration.test_live_stream import _refusal, _watch
from tests.integration.test_project_reach import (
    _a_project_with_everything,
    _bearer,
    _routes,
    _signed_in,
)
from tests.integration.test_run_execution import _short_test

pytestmark = pytest.mark.integration

ROLES = tuple(PROJECT_ROLE_PERMISSIONS)


@dataclass
class People:
    admin: httpx.Client
    made: list[str] = field(default_factory=list)
    clients: list[httpx.Client] = field(default_factory=list)

    def one(self, org_role: str) -> tuple[str, str, httpx.Client]:
        """Address, id, and signed in."""
        email = f"in-{uuid.uuid4().hex[:10]}@example.com"
        invited = self.admin.post(
            "/api/v1/users", json={"email": email, "name": f"One {email[3:9]}", "orgRole": org_role}
        )
        assert invited.status_code == 201, invited.text
        self.made.append(invited.json()["id"])
        self.clients.append(_signed_in(email, invited.json()["temporaryPassword"]))
        return email, invited.json()["id"], self.clients[-1]


@pytest.fixture(scope="module")
def people() -> Iterator[People]:
    admin = _signed_in(**ADMIN)
    everybody = People(admin)
    yield everybody
    # A guest would stop the migration from being taken back.
    for user_id in everybody.made:
        admin.patch(f"/api/v1/users/{user_id}", json={"orgRole": "VIEWER"})
        admin.post(f"/api/v1/users/{user_id}/deactivate")
    for client in (admin, *everybody.clients):
        client.close()


def _access(client: httpx.Client, project_id: str, access: str) -> httpx.Response:
    return client.put(f"/api/v1/projects/{project_id}/access", json={"access": access})


def _join(client: httpx.Client, project_id: str, email: str, role: str) -> httpx.Response:
    return client.post(
        f"/api/v1/projects/{project_id}/members", json={"email": email, "role": role}
    )


@pytest.fixture(scope="module")
def ids(people: People) -> Iterator[dict[str, str]]:
    """A closed project with one of everything."""
    found = _a_project_with_everything(people.admin)
    assert _access(people.admin, found["project_id"], "MEMBERS").status_code == 200
    yield found
    _access(people.admin, found["project_id"], "ORGANIZATION")
    people.admin.delete(f"/api/v1/schedules/{found['schedule_id']}")


@pytest.fixture(scope="module")
def members(people: People, ids: dict[str, str]) -> dict[str, httpx.Client]:
    """One for each role. Guests, so that only the role in the project can count."""
    found = {}
    for role in ROLES:
        email, _, found[role] = people.one("GUEST")
        joined = _join(people.admin, ids["project_id"], email, role)
        assert joined.status_code == 201, joined.text
    return found


# What each route needs, where the method does not say it.
NEEDS = {
    ("post", "/api/v1/tests/{test_id}/runs"): Permission.TEST_EXECUTE,
    ("post", "/api/v1/runs/{run_id}/stop"): Permission.TEST_EXECUTE,
    ("post", "/api/v1/runs/{run_id}/cancel"): Permission.TEST_EXECUTE,
    ("put", "/api/v1/projects/{project_id}/limits"): Permission.ADMIN_SYSTEM,
    ("patch", "/api/v1/projects/{project_id}"): Permission.PROJECT_WRITE,
    ("delete", "/api/v1/projects/{project_id}"): Permission.PROJECT_WRITE,
}


def _needs(method: str, path: str) -> Permission:
    if re.search(r"/(members|groups|access)\b", path):
        return Permission.PROJECT_ADMIN
    if (method, path) in NEEDS:
        return NEEDS[method, path]
    return Permission.TEST_READ if method == "get" else Permission.TEST_WRITE


def test_each_role_may_do_its_own_and_no_more(
    ids: dict[str, str], members: dict[str, httpx.Client]
) -> None:
    """Every route there is, with real ids, so that 403 is about the role."""
    refused = dict.fromkeys(ROLES, 0)
    for method in ("get", "post", "put", "patch", "delete"):
        for path in _routes(method):
            # Not somebody who is there, whom it would remove.
            url = re.sub(r"{(\w+)}", lambda it: ids.get(it[1], str(uuid.uuid4())), path)
            for role, client in members.items():
                may = _needs(method, path) in PROJECT_ROLE_PERMISSIONS[role]
                if may and method != "get":
                    # Asked with a body below. Here it would delete the project.
                    continue
                answer = client.request(
                    method.upper(), url, json=None if method in ("get", "delete") else {}
                )
                refused[role] += not may
                where = (role, method, path, answer.status_code, answer.text[:200])
                assert (answer.status_code != 403) if may else (answer.status_code == 403), where
    assert refused["VIEWER"] > refused["TESTER"] > refused["PERFORMANCE_ENGINEER"] > 5
    assert refused["PROJECT_ADMIN"] == 1, "the ceilings, which are the organisation's"


def test_each_role_can_do_what_it_is_for(
    ids: dict[str, str], members: dict[str, httpx.Client]
) -> None:
    version = members["VIEWER"].get(f"/api/v1/tests/{ids['test_id']}").json()["version"]
    run = f"/api/v1/tests/{ids['test_id']}/runs"
    rename = {"version": version, "name": "Renamed"}
    for role, may_run, may_write in (
        ("VIEWER", False, False),
        ("TESTER", True, False),
        ("PERFORMANCE_ENGINEER", True, True),
        ("PROJECT_ADMIN", True, True),
    ):
        client = members[role]
        started = client.post(run, json={"check": True})
        assert started.status_code == (201 if may_run else 403), (role, started.text)
        if may_run:
            assert client.post(f"/api/v1/runs/{started.json()['id']}/cancel").status_code == 200
        changed = client.patch(f"/api/v1/tests/{ids['test_id']}", json=rename)
        assert changed.status_code == (200 if may_write else 403), (role, changed.text)
        if may_write:
            rename["version"] = changed.json()["version"]
        # What a page goes by is what the server goes by.
        held = client.get(f"/api/v1/projects/{ids['project_id']}").json()["permissions"]
        assert set(held) == {str(it) for it in PROJECT_ROLE_PERMISSIONS[role]}


def test_a_guest_sees_their_project_and_nothing_else(
    ids: dict[str, str], members: dict[str, httpx.Client], people: People
) -> None:
    elsewhere = _short_test(people.admin)
    guest = members["PROJECT_ADMIN"]
    projects = guest.get("/api/v1/projects?limit=200").json()["items"]
    assert [item["id"] for item in projects] == [ids["project_id"]]
    runs = guest.get("/api/v1/runs?limit=200").json()["items"]
    assert runs and {item["projectId"] for item in runs} == {ids["project_id"]}
    # An open one, which anybody else in the organisation sees.
    assert guest.get(f"/api/v1/tests/{elsewhere}").status_code == 404
    # What is shared has names that are about other projects.
    assert guest.get("/api/v1/credentials?limit=200").json()["items"] == []
    for path in ("target-policy", "users", "audit-logs", "api-keys", "organization-settings"):
        assert guest.get(f"/api/v1/{path}").status_code == 403, path
    refused = guest.post("/api/v1/projects", json={"name": "Mine", "projectKey": "MINE"})
    assert refused.status_code == 403
    said = guest.get(f"/api/v1/projects/{ids['project_id']}/access").json()
    assert said["losesNames"] == [] and said["sharedSecrets"] == []
    assert not [item for item in said["goesOn"] if item["name"] and item["kind"] != "GITHUB"]

    # And one of no project has empty lists, not an error on the first page they open.
    _, _, nobody = people.one("GUEST")
    for path in ("projects", "runs"):
        assert nobody.get(f"/api/v1/{path}").json()["items"] == [], path
    assert nobody.get("/api/v1/generator-pools").status_code == 403


def test_in_an_open_project_a_role_only_adds(people: People) -> None:
    test_id = _short_test(people.admin)
    project = people.admin.get(f"/api/v1/tests/{test_id}").json()["projectId"]
    email, user_id, viewer = people.one("VIEWER")
    engineer_email, _, engineer = people.one("PERFORMANCE_ENGINEER")
    path, body = f"/api/v1/tests/{test_id}/copy", {"name": "Copy"}
    assert viewer.post(path, json=body).status_code == 403
    assert _join(people.admin, project, email, "PERFORMANCE_ENGINEER").status_code == 201
    # At once, and not when their token is renewed.
    assert viewer.post(path, json=body).status_code == 201
    assert _join(people.admin, project, engineer_email, "VIEWER").status_code == 201
    assert engineer.post(path, json=body).status_code == 201

    # Closed, the role in the organisation counts for nothing.
    assert _access(people.admin, project, "MEMBERS").status_code == 200
    assert engineer.post(path, json=body).status_code == 403
    assert viewer.post(path, json=body).status_code == 201
    member = f"/api/v1/projects/{project}/members/{user_id}"
    assert people.admin.patch(member, json={"role": "VIEWER"}).status_code == 200
    assert viewer.post(path, json=body).status_code == 403
    assert people.admin.delete(member).status_code == 204
    assert viewer.post(path, json=body).status_code == 404
    assert _access(people.admin, project, "ORGANIZATION").status_code == 200
    assert viewer.post(path, json=body).status_code == 403


def _new_project(client: httpx.Client) -> httpx.Response:
    key = f"N{uuid.uuid4().hex[:8].upper()}"
    return client.post("/api/v1/projects", json={"name": key, "projectKey": key})


def test_whoever_makes_a_project_administers_it(people: People) -> None:
    email, user_id, engineer = people.one("PERFORMANCE_ENGINEER")
    other_email, other_id, other = people.one("PERFORMANCE_ENGINEER")
    project = _new_project(engineer).json()["id"]
    assert "project.admin" not in other.get(f"/api/v1/projects/{project}").json()["permissions"]
    assert _access(other, project, "MEMBERS").status_code == 403
    assert _access(engineer, project, "MEMBERS").status_code == 200
    assert other.get(f"/api/v1/projects/{project}").status_code == 404
    assert _access(other, project, "ORGANIZATION").status_code == 404

    assert _join(engineer, project, other_email.upper(), "PROJECT_ADMIN").status_code == 201
    assert _join(engineer, project, other_email, "VIEWER").status_code == 409
    listed = other.get(f"/api/v1/projects/{project}/members").json()["items"]
    assert {(item["email"], item["role"]) for item in listed} == {
        (email, "PROJECT_ADMIN"),
        (other_email, "PROJECT_ADMIN"),
    }
    # The last one may go, and the organisation's administrator can name another.
    for who, which in ((other, user_id), (other, other_id)):
        assert who.delete(f"/api/v1/projects/{project}/members/{which}").status_code == 204
    assert other.get(f"/api/v1/projects/{project}").status_code == 404
    assert _join(people.admin, project, email, "PROJECT_ADMIN").status_code == 201
    assert engineer.get(f"/api/v1/projects/{project}").status_code == 200

    trail = people.admin.get(f"/api/v1/audit-logs?entityId={project}&limit=50").json()["items"]
    assert [item["action"] for item in reversed(trail)] == [
        "project.created",
        "project.access_changed",
        "project.member_added",
        "project.member_removed",
        "project.member_removed",
        "project.member_added",
    ]
    assert trail[1]["metadata"] == {"userId": other_id, "role": "PROJECT_ADMIN"}
    assert trail[4]["metadata"] == {"before": "ORGANIZATION", "after": "MEMBERS"}
    _access(people.admin, project, "ORGANIZATION")


def test_who_cannot_be_added(people: People, ids: dict[str, str]) -> None:
    project = ids["project_id"]
    unknown = _join(people.admin, project, "nobody@example.com", "VIEWER")
    assert unknown.status_code == 422 and "as a guest" in unknown.text
    email, _, _ = people.one("VIEWER")
    assert _join(people.admin, project, email, "ORG_ADMIN").status_code == 422
    assert _join(people.admin, project, email, "GUEST").status_code == 422
    nobody = f"/api/v1/projects/{project}/members/{uuid.uuid4()}"
    assert people.admin.patch(nobody, json={"role": "VIEWER"}).status_code == 404
    assert people.admin.delete(nobody).status_code == 404


def test_new_projects_can_begin_closed(people: People) -> None:
    _, _, engineer = people.one("PERFORMANCE_ENGINEER")
    _, _, other = people.one("PERFORMANCE_ENGINEER")
    settings = "/api/v1/organization-settings"
    assert people.admin.get(settings).json()["newProjects"] == "ORGANIZATION"
    assert engineer.put(settings, json={"newProjects": "MEMBERS"}).status_code == 403
    assert people.admin.put(settings, json={"newProjects": "MEMBERS"}).status_code == 200
    try:
        made = _new_project(engineer)
        # The database would refuse a row that whoever wrote it could not see.
        assert made.status_code == 201, made.text
        assert made.json()["access"] == "MEMBERS"
        assert "project.admin" in made.json()["permissions"]
        path = f"/api/v1/projects/{made.json()['id']}"
        assert engineer.get(path).status_code == 200
        assert other.get(path).status_code == 404
        _access(people.admin, made.json()["id"], "ORGANIZATION")
    finally:
        people.admin.put(settings, json={"newProjects": "ORGANIZATION"})


def test_closing_says_first_what_it_does(people: People) -> None:
    admin = people.admin
    test_id = _short_test(admin)
    project = admin.get(f"/api/v1/tests/{test_id}").json()["projectId"]
    email, _, _ = people.one("PERFORMANCE_ENGINEER")
    name = f"One {email[3:9]}"
    path = f"/api/v1/projects/{project}/access"
    key = admin.post("/api/v1/api-keys", json={"name": "for all", "scopes": ["test.read"]}).json()
    own = {"name": "for it", "scopes": ["test.read"], "projectIds": [project]}
    limited = admin.post("/api/v1/api-keys", json=own).json()
    run = admin.post(f"/api/v1/tests/{test_id}/runs").json()["id"]
    admin.post(f"/api/v1/runs/{run}/cancel")
    try:
        before = admin.get(path).json()
        assert before["access"] == "ORGANIZATION"
        assert before["loses"] >= 1
        assert before["loses"] > 50 or name in before["losesNames"]
        reaches = [it["name"] for it in before["goesOn"] if it["kind"] == "API_KEY"]
        assert "for all" in reaches and "for it" not in reaches
        # The plan reads both, and they are for every project.
        assert {"API_HOST", "API_TOKEN"} <= set(before["sharedSecrets"])

        assert _join(admin, project, email, "VIEWER").status_code == 201
        assert admin.get(path).json()["loses"] == before["loses"] - 1
        after = _access(admin, project, "MEMBERS").json()
        assert after["access"] == "MEMBERS" and after["loses"] == 0
        # Nothing was taken away without being said: what goes on is still there.
        with _as_key(limited["secret"]) as client:
            assert client.get(f"/api/v1/tests/{test_id}").status_code == 200
    finally:
        _access(admin, project, "ORGANIZATION")
        for made in (key, limited):
            admin.delete(f"/api/v1/api-keys/{made['id']}")


def test_stop_everything_stops_what_they_may_and_says_that_some_go_on(people: People) -> None:
    mine, other = _short_test(people.admin, seconds=60), _short_test(people.admin, seconds=60)
    project = people.admin.get(f"/api/v1/tests/{mine}").json()["projectId"]
    # Sees both, and may stop one.
    email, _, viewer = people.one("VIEWER")
    path = "/api/v1/runs/cancel-all"
    assert viewer.post(path).status_code == 403
    assert _join(people.admin, project, email, "TESTER").status_code == 201
    runs = [
        people.admin.post(f"/api/v1/tests/{test_id}/runs").json()["id"] for test_id in (mine, other)
    ]
    try:
        answer = viewer.post(path).json()
        assert answer["cancelled"] == [runs[0]] and answer["left"] >= 1
        status = people.admin.get(f"/api/v1/runs/{runs[1]}/status").json()["status"]
        assert status != "CANCELLED"
        assert people.admin.post(path).json()["left"] == 0
    finally:
        people.admin.post(path)


def test_a_guest_watches_a_run_of_their_project(
    ids: dict[str, str], members: dict[str, httpx.Client], people: People
) -> None:
    """They hold nothing in the organisation, and the socket asked there."""
    _, _, nobody = people.one("GUEST")
    path = f"/api/v1/tests/{ids['test_id']}/runs"
    run_id = str(members["TESTER"].post(path).json()["id"])

    async def watch() -> str:
        # Not there for them, rather than a token to renew: a page would ask for ever.
        assert await _refusal(run_id, _bearer(nobody)) == 4404
        async with _watch(run_id, _bearer(members["VIEWER"])) as socket:
            return str(json.loads(await asyncio.wait_for(socket.recv(), 10))["runId"])

    try:
        assert asyncio.run(watch()) == run_id
    finally:
        members["TESTER"].post(f"/api/v1/runs/{run_id}/cancel")


async def test_a_test_runs_the_plans_of_its_own_project(
    people: People, admin_org: uuid.UUID
) -> None:
    """Whoever may only read a project could run its plan from one of their own, with its Git
    secret, and show the results to everybody."""
    _, _, engineer = people.one("PERFORMANCE_ENGINEER")
    test_id = _short_test(engineer)
    test = engineer.get(f"/api/v1/tests/{test_id}").json()
    [plan] = test["plans"]
    elsewhere = _new_project(engineer).json()["id"]
    body = {"name": "Borrowed", "configuration": test["configuration"], "plans": [plan]}
    refused = engineer.post(f"/api/v1/projects/{elsewhere}/tests", json=body)
    assert refused.status_code == 422, refused.text
    assert refused.json()["error"]["details"]["scriptRepoIds"] == [plan["scriptRepoId"]]

    # One from before that was refused is told what to do, and does not run.
    async with session_for_org(admin_org, EVERYTHING) as session:
        await session.execute(
            sa.text("UPDATE script_repos SET project_id = :p WHERE id = :id"),
            {"p": elsewhere, "id": plan["scriptRepoId"]},
        )
    for path in ("runs", "validate"):
        answer = engineer.post(f"/api/v1/tests/{test_id}/{path}")
        assert answer.status_code == 422, answer.text
        assert "in a repository of another project" in answer.text


def test_a_mistyped_address_is_not_found(members: dict[str, httpx.Client]) -> None:
    assert members["VIEWER"].get("/api/v1/tests/not-an-id").status_code == 404
