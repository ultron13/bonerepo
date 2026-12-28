"""Secrets and keys that are for one project, asked for from another one."""

import asyncio
import base64
import json
import os
import re
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING, NOTHING, Reach, key, person
from plimsoll_api.db.session import session_for_org
from plimsoll_api.security.permissions import Permission
from plimsoll_api.security.tokens import issue_agent_token
from plimsoll_api.seed import FIXTURE_TOKEN
from plimsoll_api.services import credentials
from tests.integration.test_agent_channel import _open
from tests.integration.test_api_keys import _as_key
from tests.integration.test_key_rotation import CURRENT, _rotate
from tests.integration.test_preflight import _checks, _detail, _validate
from tests.integration.test_project_reach import _a_project_with_everything, _routes
from tests.integration.test_run_execution import _short_test
from tests.integration.test_users_api import _drop_org, _make_org_with_one_admin

pytestmark = pytest.mark.integration

Store = Callable[..., httpx.Response]
Issue = Callable[..., dict[str, Any]]
RUNS = ["project.read", "test.read", "test.execute"]


@pytest.fixture
def store(admin_client: httpx.Client) -> Iterator[Store]:
    """Left behind, one would stop the migration from being taken back."""
    made: list[str] = []

    def one(name: str, secret: str, project: str | None, kind: str = "VARIABLE") -> httpx.Response:
        body = {"name": name, "secret": secret, "kind": kind, "projectId": project}
        answer = admin_client.post("/api/v1/credentials", json=body)
        if answer.status_code == 201:
            made.append(answer.json()["id"])
        return answer

    yield one
    for credential_id in made:
        gone = admin_client.delete(f"/api/v1/credentials/{credential_id}")
        assert gone.status_code in (204, 404), gone.text


@pytest.fixture
def issue(admin_client: httpx.Client) -> Iterator[Issue]:
    made: list[str] = []

    def one(projects: list[str] | None, scopes: list[str] | None = None) -> dict[str, Any]:
        body = {"name": "for one", "scopes": scopes or RUNS, "projectIds": projects}
        answer = admin_client.post("/api/v1/api-keys", json=body)
        assert answer.status_code == 201, answer.text
        made.append(answer.json()["id"])
        return dict(answer.json())

    yield one
    for key_id in made:
        admin_client.delete(f"/api/v1/api-keys/{key_id}")


def _test_in_a_project(client: httpx.Client, seconds: int = 10) -> tuple[str, str, str]:
    """Test, project, repository."""
    test_id = _short_test(client, seconds=seconds)
    test = client.get(f"/api/v1/tests/{test_id}").json()
    return test_id, test["projectId"], test["plans"][0]["scriptRepoId"]


def test_a_plan_finds_its_own_project_s_secret_first(
    admin_client: httpx.Client, store: Store
) -> None:
    mine, project, _ = _test_in_a_project(admin_client)
    other, *_ = _test_in_a_project(admin_client)
    made = store("API_HOST", "only.mine.invalid", project)
    assert made.status_code == 201, made.text
    assert made.json()["projectId"] == project

    body = _validate(admin_client, mine)
    assert "only.mine.invalid" in _detail(body, "TARGET_ALLOWED")
    # The shared one is still everybody else's.
    assert _checks(_validate(admin_client, other))["TARGET_ALLOWED"] == "PASS"

    assert store("API_HOST", "again", project).status_code == 409
    # And one that is nowhere else is missing everywhere else.
    name = f"V{uuid.uuid4().hex[:8]}"
    assert store(name, "x", project).status_code == 201


async def test_a_generator_is_sent_its_own_project_s_value(
    admin_client: httpx.Client, admin_org: uuid.UUID, store: Store
) -> None:
    test_id, project, _ = _test_in_a_project(admin_client)
    other, *_ = _test_in_a_project(admin_client)
    assert store("API_TOKEN", "only-mine", project).status_code == 201

    async def sent(which: str) -> dict[str, str]:
        started = await asyncio.to_thread(admin_client.post, f"/api/v1/tests/{which}/runs")
        assert started.status_code == 201, started.text
        run_id = uuid.UUID(started.json()["id"])
        token = issue_agent_token(run_id, ordinal=0, org_id=admin_org, ttl_seconds=300)
        try:
            async with await _open(run_id, token) as socket:
                await socket.send(
                    json.dumps({"type": "register", "ordinal": 0, "version": "0.1.0"})
                )
                return dict(json.loads(await socket.recv())["variables"])
        finally:
            await asyncio.to_thread(admin_client.post, f"/api/v1/runs/{run_id}/cancel")

    assert (await sent(test_id))["API_TOKEN"] == "only-mine"
    assert (await sent(other))["API_TOKEN"] != "only-mine"


def _repository(project: str, credential: str) -> tuple[str, dict[str, str]]:
    return f"/api/v1/projects/{project}/script-repos", {
        "name": f"repo-{uuid.uuid4().hex[:6]}",
        "repoUrl": "http://script-fixture/private/plans.git",
        "planPath": "perf/checkout.jmx",
        "credentialId": credential,
    }


async def test_a_repository_cannot_use_another_project_s_token(
    admin_client: httpx.Client, admin_org: uuid.UUID, store: Store
) -> None:
    """By id, which is how somebody would who had seen it once."""
    _, project, _ = _test_in_a_project(admin_client)
    _, elsewhere, its_repo = _test_in_a_project(admin_client)
    token = store(f"t-{uuid.uuid4().hex[:8]}", FIXTURE_TOKEN, project, "GIT_TOKEN").json()["id"]
    client = admin_client

    path, body = _repository(elsewhere, token)
    refused = client.post(path, json=body)
    unknown = client.post(path, json={**body, "credentialId": str(uuid.uuid4())})
    assert refused.status_code == unknown.status_code == 422, refused.text
    # Not "it is another project's", which would say that there is one.
    assert refused.json()["error"]["message"] == unknown.json()["error"]["message"]
    for field in ("credentialId", "verdictCredentialId"):
        changed = client.patch(f"/api/v1/script-repos/{its_repo}", json={field: token})
        assert changed.status_code == 422, (field, changed.text)

    path, body = _repository(project, token)
    own = client.post(path, json=body)
    assert own.status_code == 201, own.text
    repo_id = own.json()["id"]
    try:
        verified = client.post(f"/api/v1/script-repos/{repo_id}/verify")
        assert verified.json()["ok"] is True, verified.text

        # And if a row said so all the same, it is not opened.
        async def give_to(owner: str) -> None:
            async with session_for_org(admin_org, EVERYTHING) as session:
                await session.execute(
                    sa.text("UPDATE script_repos SET project_id = :p WHERE id = :id"),
                    {"p": owner, "id": repo_id},
                )

        await give_to(elsewhere)
        lost = client.post(f"/api/v1/script-repos/{repo_id}/verify")
        assert lost.status_code == 422 and "no longer exists" in lost.text, lost.text
        async with session_for_org(admin_org, EVERYTHING) as session:
            for asked, opens in ((project, True), (elsewhere, False)):
                found = await credentials.secret_for(session, uuid.UUID(token), uuid.UUID(asked))
                assert (found is not None) is opens
    finally:
        client.patch(f"/api/v1/script-repos/{repo_id}", json={"credentialId": None})


async def test_a_secret_moved_to_another_project_does_not_open(
    admin_client: httpx.Client, admin_org: uuid.UUID, store: Store
) -> None:
    _, project, _ = _test_in_a_project(admin_client)
    _, elsewhere, _ = _test_in_a_project(admin_client)
    name = f"V{uuid.uuid4().hex[:8]}"
    made = store(name, "sealed", project).json()["id"]
    for to in (elsewhere, None):
        with pytest.raises(Exception, match="failed authentication"):
            async with session_for_org(admin_org, EVERYTHING) as session:
                await session.execute(
                    sa.text("UPDATE credentials SET project_id = :p WHERE id = :id"),
                    {"p": to, "id": made},
                )
                await credentials.variables(session, uuid.UUID(elsewhere))


async def test_the_key_can_be_rotated_under_a_project_s_secret(
    admin_client: httpx.Client, admin_org: uuid.UUID, store: Store
) -> None:
    _, project, _ = _test_in_a_project(admin_client)
    name = f"V{uuid.uuid4().hex[:8]}"
    assert store(name, "kept", project).status_code == 201
    new = base64.urlsafe_b64encode(os.urandom(32)).decode()
    assert await asyncio.to_thread(_rotate, new, CURRENT) > 0
    await asyncio.to_thread(_rotate, CURRENT, new)
    async with session_for_org(admin_org, EVERYTHING) as session:
        assert (await credentials.variables(session, uuid.UUID(project)))[name] == "kept"


async def test_the_database_hides_a_secret_with_its_project(
    admin_client: httpx.Client, admin_org: uuid.UUID, store: Store, issue: Issue
) -> None:
    _, project, _ = _test_in_a_project(admin_client)
    _, elsewhere, _ = _test_in_a_project(admin_client)
    made = store(f"V{uuid.uuid4().hex[:8]}", "x", project).json()["id"]
    its_key, other_key = (uuid.UUID(issue([where])["id"]) for where in (project, elsewhere))

    async def sees(reach: Reach) -> tuple[bool, bool]:
        """The secret, and whether anything that is shared."""
        async with session_for_org(admin_org, reach) as session:
            mine = await session.scalar(
                sa.text("SELECT count(*) FROM credentials WHERE id = :id"), {"id": made}
            )
            shared = await session.scalar(
                sa.text("SELECT count(*) FROM credentials WHERE project_id IS NULL")
            )
        return mine == 1, bool(shared)

    # The project is open, so a colleague sees that there is one.
    for reach in (EVERYTHING, person(uuid.uuid4()), key(its_key)):
        assert await sees(reach) == (True, True), reach
    # The empty one is 0.1.6 beside this schema, which would give it to every plan.
    for reach in (key(other_key), key(uuid.uuid4()), NOTHING, Reach("")):
        assert await sees(reach) == (False, True), reach


def test_a_secret_is_only_made_for_a_project_that_is_there(store: Store) -> None:
    assert store("x", "x", str(uuid.uuid4())).status_code == 404
    elsewhere, _ = _make_org_with_one_admin()
    try:
        assert store("x", "x", str(elsewhere)).status_code == 404
    finally:
        _drop_org(elsewhere)


def test_a_key_for_a_project_reaches_that_one_only(
    admin_client: httpx.Client, store: Store, issue: Issue
) -> None:
    test_id, project, _ = _test_in_a_project(admin_client, seconds=60)
    other_test, elsewhere, _ = _test_in_a_project(admin_client, seconds=60)
    hidden = store(f"V{uuid.uuid4().hex[:8]}", "x", elsewhere).json()
    made = issue([project], [*RUNS, "project.write", "script.read"])
    assert made["projectIds"] == [project]
    other_run = admin_client.post(f"/api/v1/tests/{other_test}/runs").json()["id"]
    try:
        with _as_key(made["secret"]) as client:
            described = client.get("/api/v1/api-keys/current")
            assert described.json()["projectIds"] == [project]
            listed = client.get("/api/v1/projects?limit=200").json()["items"]
            assert [item["id"] for item in listed] == [project]
            assert client.get("/api/v1/runs?limit=200").json()["items"] == []

            for path in (f"projects/{elsewhere}", f"tests/{other_test}", f"runs/{other_run}"):
                assert client.get(f"/api/v1/{path}").status_code == 404, path
            for path in (
                f"tests/{other_test}/runs",
                f"runs/{other_run}/stop",
                f"runs/{other_run}/cancel",
            ):
                assert client.post(f"/api/v1/{path}").status_code == 404, path

            mine = client.post(f"/api/v1/tests/{test_id}/runs")
            assert mine.status_code == 201, mine.text
            # Every run that it can see, and somebody else's goes on.
            stopped = client.post("/api/v1/runs/cancel-all").json()["cancelled"]
            assert stopped == [mine.json()["id"]]
            status = admin_client.get(f"/api/v1/runs/{other_run}/status").json()["status"]
            assert status not in ("CANCELLED", "STOPPING"), status

            names = client.get("/api/v1/credentials?limit=200").json()["items"]
            assert names and hidden["name"] not in {item["name"] for item in names}
            asked = client.get("/api/v1/credentials", params={"projectId": elsewhere})
            assert asked.status_code == 404
            # It would make one that it cannot see.
            body = {"name": "Mine", "projectKey": f"M{uuid.uuid4().hex[:8].upper()}"}
            refused = client.post("/api/v1/projects", json=body)
            assert refused.status_code == 403, refused.text
    finally:
        admin_client.post(f"/api/v1/runs/{other_run}/cancel")


def test_no_route_lets_a_key_into_another_project(admin_client: httpx.Client, issue: Issue) -> None:
    """With every right that such a key can hold, and what is really there. A made-up
    member is not found whether or not anybody asked for the project."""
    ids = _a_project_with_everything(admin_client)
    _, project, _ = _test_in_a_project(admin_client)
    invited = admin_client.post(
        "/api/v1/users",
        json={"email": f"key-{uuid.uuid4().hex[:8]}@example.com", "name": "K"},
    ).json()
    ids["user_id"] = invited["id"]
    members = f"/api/v1/projects/{ids['project_id']}/members"
    joined = admin_client.post(members, json={"email": invited["email"], "role": "VIEWER"})
    assert joined.status_code == 201, joined.text
    bodies = {
        "/api/v1/projects/{project_id}/members/{user_id}": {"role": "PROJECT_ADMIN"},
        "/api/v1/projects/{project_id}/members": {"email": invited["email"], "role": "TESTER"},
        "/api/v1/projects/{project_id}/access": {"access": "MEMBERS"},
    }
    every = [str(it) for it in Permission if it is not Permission.ADMIN_SYSTEM]
    asked = 0
    with _as_key(issue([project], every)["secret"]) as client:
        for method in ("get", "post", "put", "patch", "delete"):
            for path in _routes(method):
                url = re.sub(r"{(\w+)}", lambda it: ids.get(it[1], str(uuid.uuid4())), path)
                body = None if method in ("get", "delete") else bodies.get(path, {})
                answer = client.request(method.upper(), url, json=body)
                # 403 is for what is the organisation's own, and says nothing of a project.
                expected = 403 if (method, path.rpartition("/")[2]) == ("put", "limits") else 404
                assert answer.status_code == expected, (method, path, answer.text[:200])
                asked += 1
    assert asked > 40
    [left] = [
        it for it in admin_client.get(members).json()["items"] if it["userId"] == invited["id"]
    ]
    assert left["role"] == "VIEWER"
    admin_client.post(f"/api/v1/users/{invited['id']}/deactivate")


def test_a_key_for_a_project_that_would_reach_further_is_refused(
    admin_client: httpx.Client,
) -> None:
    _, project, _ = _test_in_a_project(admin_client)

    def asked(projects: Any, scopes: list[str]) -> httpx.Response:
        body = {"name": "no", "scopes": scopes, "projectIds": projects}
        return admin_client.post("/api/v1/api-keys", json=body)

    # With it, a key could make another for everything.
    assert asked([project], ["admin.system"]).status_code == 422
    # None at all is not the same as leaving it out, and is not taken for it.
    assert asked([], RUNS).status_code == 422
    assert asked([project, str(uuid.uuid4())], RUNS).status_code == 404


async def test_the_version_before_does_not_know_a_project_s_key(
    admin_org: uuid.UUID, admin_client: httpx.Client, issue: Issue
) -> None:
    """It would let it into everything. This is what 0.1.6 asks during an upgrade."""
    _, project, _ = _test_in_a_project(admin_client)
    limited, whole = issue([project]), issue(None)
    assert whole["projectIds"] is None
    async with session_for_org(admin_org, EVERYTHING) as session:
        found = {
            made["id"]: await session.scalar(
                sa.text(
                    "SELECT count(*) FROM auth_api_key("
                    "  (SELECT key_hash FROM api_keys WHERE id = :id))"
                ),
                {"id": made["id"]},
            )
            for made in (limited, whole)
        }
    assert found == {limited["id"]: 0, whole["id"]: 1}
