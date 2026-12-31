"""Roles from the groups of the identity provider, from a sign-in to what somebody reaches.

ADR-0015. Most people here sign in through the provider that the stack runs, and what they
may do is asked over HTTP. What only time does is written into the table.
"""

import asyncio
import re
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from plimsoll_api.db.reach import EVERYTHING, guest, person
from plimsoll_api.db.session import session_for_org
from plimsoll_api.repositories import groups as repo
from plimsoll_api.repositories import identity_providers, users_admin
from plimsoll_api.security.oidc import Identity
from plimsoll_api.security.tokens import AccessClaims
from plimsoll_api.services import groups as groups_service
from plimsoll_api.services import oidc
from tests.integration.conftest import API_URL
from tests.integration.test_project_members import (  # noqa: F401
    People,
    _access,
    _join,
    _new_project,
    ids,
    people,
)
from tests.integration.test_project_reach import _as_owner, _routes
from tests.integration.test_schedules import _due
from tests.integration.test_sso import DOMAIN, ISSUER, _sign_in, _token_from, configured  # noqa: F401
from tests.integration.test_users_api import _drop_org, _make_org_with_one_admin

pytestmark = pytest.mark.integration

ORG_GROUPS = "/api/v1/organization-groups"


def _new(who: str) -> str:
    return f"{who}-{uuid.uuid4().hex[:8]}"


class Somebody:
    """Who signs in through the provider, as often as a test needs."""

    def __init__(self, start_url: str, who: str = "somebody") -> None:
        self.email = f"{_new(who)}@{DOMAIN}"
        self.start_url = start_url
        self.client = httpx.Client(base_url=API_URL, timeout=30)

    def signs_in(self, *groups: str, **said: str) -> httpx.Client:
        if groups:
            said["plimsoll_groups"] = ",".join(groups)
        answer = _sign_in(self.start_url, plimsoll_email=self.email, **said)
        assert answer.status_code == 302, answer.text
        self.client.headers["Authorization"] = f"Bearer {_token_from(answer)}"
        return self.client

    @property
    def me(self) -> dict[str, Any]:
        found: dict[str, Any] = self.client.get("/api/v1/auth/me").json()
        return found


def _give(admin: httpx.Client, path: str, group: str, role: str, **also: str) -> str:
    made = admin.post(path, json={"group": group, "role": role, **also})
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


@pytest.fixture
def project(people: People) -> Iterator[str]:  # noqa: F811
    """Closed, and made by an administrator."""
    made = _new_project(people.admin)
    assert made.status_code == 201, made.text
    path = str(made.json()["id"])
    assert _access(people.admin, path, "MEMBERS").status_code == 200
    yield path
    for row in people.admin.get(f"/api/v1/projects/{path}/groups").json()["items"]:
        people.admin.delete(f"/api/v1/projects/{path}/groups/{row['id']}")
    _access(people.admin, path, "ORGANIZATION")


@pytest.fixture
def org_groups(people: People, configured: dict[str, str]) -> Iterator[None]:  # noqa: F811
    yield
    for row in people.admin.get(ORG_GROUPS).json()["items"]:
        if row["group"] != "plimsoll-admins":
            people.admin.delete(f"{ORG_GROUPS}/{row['id']}")


def _last_seen(org: str, email: str, ago: timedelta) -> None:
    _as_owner(
        org,
        "UPDATE user_groups SET seen_at = :at WHERE user_id = "
        "(SELECT id FROM users WHERE email = :email)",
        at=datetime.now(UTC) - ago,
        email=email,
    )


def test_a_group_opens_a_closed_project_and_leaving_it_closes_every_route(
    people: People,  # noqa: F811
    ids: dict[str, str],  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    """The premise. Nobody added them, and every route is asked once they have left."""
    group = _new("team")
    path = f"/api/v1/projects/{ids['project_id']}/groups"
    role = _give(people.admin, path, group, "PERFORMANCE_ENGINEER")
    somebody = Somebody(configured["startUrl"])
    try:
        client = somebody.signs_in(group, "another")
        seen = client.get(f"/api/v1/projects/{ids['project_id']}")
        assert seen.status_code == 200, seen.text
        assert "test.write" in seen.json()["permissions"]
        assert "project.admin" not in seen.json()["permissions"]
        assert client.get(f"/api/v1/runs/{ids['run_id']}").status_code == 200

        client = somebody.signs_in("another")
        for method in ("get", "post", "put", "patch", "delete"):
            for route in _routes(method):
                url = re.sub(r"{(\w+)}", lambda it: ids.get(it[1], str(uuid.uuid4())), route)
                answer = client.request(method, url, json=None if method == "get" else {})
                # A body can be refused first, and an administrator's route before that.
                right = (404,) if method == "get" else (403, 404, 422)
                assert answer.status_code in right, (method, route, answer.text[:200])
    finally:
        people.admin.delete(f"{path}/{role}")


def test_a_role_that_is_taken_away_is_gone_at_the_next_request(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group, path = _new("team"), f"/api/v1/projects/{project}"
    role = _give(people.admin, f"{path}/groups", group, "TESTER", name="The team")
    client = Somebody(configured["startUrl"]).signs_in(group)
    assert client.get(path).status_code == 200
    listed = people.admin.get(f"{path}/groups").json()["items"]
    assert [(it["group"], it["name"], it["role"]) for it in listed] == [
        (group, "The team", "TESTER")
    ]

    changed = people.admin.patch(f"{path}/groups/{role}", json={"role": "VIEWER"})
    assert changed.json()["role"] == "VIEWER" and changed.json()["name"] == "The team"
    assert "test.execute" not in client.get(path).json()["permissions"]

    assert people.admin.delete(f"{path}/groups/{role}").status_code == 204
    assert client.get(path).status_code == 404
    assert people.admin.delete(f"{path}/groups/{role}").status_code == 404

    # Who was in it went with its last role. It counts again from the next sign-in.
    _give(people.admin, f"{path}/groups", group, "TESTER")
    assert client.get(path).status_code == 404


def test_the_highest_role_counts(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    path = f"/api/v1/projects/{project}"
    low, high = _new("low"), _new("high")
    _give(people.admin, f"{path}/groups", low, "VIEWER")
    _give(people.admin, f"{path}/groups", high, "PERFORMANCE_ENGINEER", name="High")
    somebody = Somebody(configured["startUrl"])
    somebody.signs_in(low, high)

    def member() -> dict[str, Any]:
        found = people.admin.get(f"{path}/members").json()["items"]
        [mine] = [it for it in found if it["email"] == somebody.email]
        return dict(mine)

    assert member()["role"] == "PERFORMANCE_ENGINEER"
    assert member()["givenRole"] is None and member()["groups"] == sorted([low, "High"])

    # Nobody gave it to this person, so nobody can take it from them here.
    one = f"{path}/members/{member()['userId']}"
    assert people.admin.delete(one).status_code == 409
    refused = people.admin.patch(one, json={"role": "TESTER"})
    assert refused.status_code == 409 and "High" in refused.text, refused.text

    # By hand as well: the higher of the two, and after the group is left, that alone.
    assert _join(people.admin, project, somebody.email, "TESTER").status_code == 201
    assert member()["role"] == "PERFORMANCE_ENGINEER" and member()["givenRole"] == "TESTER"
    client = somebody.signs_in()
    assert member()["role"] == "TESTER" and member()["groups"] == []
    assert client.get(path).status_code == 200
    assert people.admin.delete(one).status_code == 204
    assert client.get(path).status_code == 404


def test_a_list_that_was_left_out_changes_nobody_and_a_sign_in_says_what_changed(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group, path = _new("team"), f"/api/v1/projects/{project}"
    _give(people.admin, f"{path}/groups", group, "TESTER")
    somebody = Somebody(configured["startUrl"])
    client = somebody.signs_in(group)
    assert somebody.signs_in(plimsoll_groups_as="left-out").get(path).status_code == 200
    assert somebody.signs_in(group).get(path).status_code == 200
    assert somebody.signs_in("other").get(path).status_code == 404

    said = people.admin.get("/api/v1/audit-logs", params={"action": "auth.sso_roles_changed"})
    mine = [it for it in said.json()["items"] if it["entityId"] == somebody.me["id"]]
    # Twice, and not for the sign-ins between that changed nothing. Newest first.
    assert [it["metadata"] for it in mine] == [
        {"projects": {project: {"before": "TESTER", "after": None}}},
        {"projects": {project: {"before": None, "after": "TESTER"}}},
    ]
    assert group not in said.text
    client.close()


def test_a_role_that_nobody_confirms_ends_after_thirty_days(
    people: People,  # noqa: F811
    project: str,
    org_groups: None,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group, path = _new("team"), f"/api/v1/projects/{project}"
    _give(people.admin, f"{path}/groups", group, "TESTER")
    _give(people.admin, ORG_GROUPS, group, "PERFORMANCE_ENGINEER")
    somebody = Somebody(configured["startUrl"])
    client = somebody.signs_in(group)
    assert somebody.me["orgRole"] == "PERFORMANCE_ENGINEER"
    for days, status, role in ((29, 200, "PERFORMANCE_ENGINEER"), (31, 404, "VIEWER")):
        _last_seen(configured["org"], somebody.email, timedelta(days=days))
        assert client.get(path).status_code == status
        assert somebody.me["orgRole"] == role
    assert somebody.signs_in(group).get(path).status_code == 200


def test_a_schedule_stops_when_its_person_is_no_longer_seen(
    people: People,  # noqa: F811
    ids: dict[str, str],  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    group = _new("team")
    path = f"/api/v1/projects/{ids['project_id']}/groups"
    role = _give(people.admin, path, group, "PERFORMANCE_ENGINEER")
    somebody = Somebody(configured["startUrl"])
    try:
        made = somebody.signs_in(group).post(
            f"/api/v1/tests/{ids['test_id']}/schedules", json={"cron": "0 3 1 1 *"}
        )
        assert made.status_code == 201, made.text
        _last_seen(configured["org"], somebody.email, timedelta(days=31))
        _due(uuid.UUID(configured["org"]), made.json()["id"], timedelta(minutes=1))
        # The other schedule of this test is not theirs, and is not due.
        stopped = _wait_for(people.admin, ids["test_id"], made.json()["id"])
        assert somebody.email in stopped["lastError"]
        assert "can no longer run tests" in stopped["lastError"]
        people.admin.delete(f"/api/v1/schedules/{made.json()['id']}")
    finally:
        people.admin.delete(f"{path}/{role}")


def _wait_for(client: httpx.Client, test_id: str, schedule_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 60
    while True:
        listed = client.get(f"/api/v1/tests/{test_id}/schedules").json()["items"]
        [mine] = [it for it in listed if it["id"] == schedule_id]
        if not mine["enabled"]:
            return dict(mine)
        assert time.monotonic() < deadline, mine
        time.sleep(1)


def test_a_group_can_have_a_role_in_the_organisation(
    people: People,  # noqa: F811
    org_groups: None,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group = _new("engineers")
    role = _give(people.admin, ORG_GROUPS, group, "PERFORMANCE_ENGINEER", name="Engineers")
    again = people.admin.post(ORG_GROUPS, json={"group": group, "role": "TESTER"})
    assert again.status_code == 409
    somebody = Somebody(configured["startUrl"])
    somebody.signs_in(group)
    listed = people.admin.get("/api/v1/users").json()["items"]
    [mine] = [it for it in listed if it["email"] == somebody.email]
    assert (mine["orgRole"], mine["givenRole"], mine["groups"]) == (
        "PERFORMANCE_ENGINEER",
        None,
        ["Engineers"],
    )
    people.admin.delete(f"{ORG_GROUPS}/{role}")
    assert somebody.me["orgRole"] == "VIEWER"


def test_a_role_that_was_given_by_hand_outlasts_a_sign_in(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    """It was a viewer's again after each. Administration alone comes from the group."""
    somebody = Somebody(configured["startUrl"])
    somebody.signs_in()
    path = f"/api/v1/users/{somebody.me['id']}"
    for given, after in (("TESTER", "TESTER"), ("GUEST", "GUEST"), ("ORG_ADMIN", "VIEWER")):
        assert people.admin.patch(path, json={"orgRole": given}).json()["givenRole"] == given
        somebody.signs_in("other")
        assert somebody.me["orgRole"] == after, given


def test_administration_from_a_group_ends_with_the_group(
    people: People,  # noqa: F811
    org_groups: None,
    configured: dict[str, str],  # noqa: F811
) -> None:
    """For somebody who had it by hand as well: nothing of it stays behind."""
    somebody = Somebody(configured["startUrl"], "boss")
    somebody.signs_in()
    path = f"/api/v1/users/{somebody.me['id']}"
    people.admin.patch(path, json={"orgRole": "ORG_ADMIN"})
    somebody.signs_in("plimsoll-admins")
    assert somebody.me["orgRole"] == "ORG_ADMIN"
    [admins] = [
        it["id"]
        for it in people.admin.get(ORG_GROUPS).json()["items"]
        if it["group"] == "plimsoll-admins"
    ]
    assert people.admin.delete(f"{ORG_GROUPS}/{admins}").status_code == 204
    assert somebody.me["orgRole"] == "VIEWER"
    # The provider's own setting says the same.
    assert people.admin.get("/api/v1/identity-provider").json()["adminGroup"] is None


def test_whoever_nobody_gave_a_role_can_be_a_guest(
    people: People,  # noqa: F811
    org_groups: None,
    configured: dict[str, str],  # noqa: F811
) -> None:
    settings = "/api/v1/organization-settings"
    kept = people.admin.get(settings).json()
    assert kept["signInRole"] == "VIEWER"
    here, chosen = Somebody(configured["startUrl"]), Somebody(configured["startUrl"])
    here.signs_in()
    chosen.signs_in()
    people.admin.patch(f"/api/v1/users/{chosen.me['id']}", json={"orgRole": "VIEWER"})
    try:
        put = people.admin.put(settings, json={**kept, "signInRole": "GUEST"})
        assert put.status_code == 200 and put.json()["signInRole"] == "GUEST"
        # A page that knows nothing of it does not turn it off.
        people.admin.put(settings, json={"newProjects": kept["newProjects"]})
        assert here.me["orgRole"] == "GUEST"
        assert chosen.me["orgRole"] == "VIEWER"
        new = Somebody(configured["startUrl"])
        assert new.signs_in().get("/api/v1/projects").json()["items"] == []
        # And a group lifts them out of it.
        group = _new("team")
        _give(people.admin, ORG_GROUPS, group, "VIEWER")
        new.signs_in(group)
        assert new.me["orgRole"] == "VIEWER"
    finally:
        people.admin.put(settings, json=kept)
    assert here.me["orgRole"] == "VIEWER"


def test_what_a_project_s_administrator_can_give(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    email, _, client = people.one("GUEST")
    path = f"/api/v1/projects/{project}/groups"
    _join(people.admin, project, email, "PERFORMANCE_ENGINEER")
    assert client.get(path).status_code == 403
    people.admin.patch(
        f"/api/v1/projects/{project}/members/{_id(people, email)}", json={"role": "PROJECT_ADMIN"}
    )
    role = _give(client, path, _new("team"), "PROJECT_ADMIN")
    for beyond in ("ORG_ADMIN", "GUEST"):
        assert client.post(path, json={"group": "x", "role": beyond}).status_code == 422
        assert client.patch(f"{path}/{role}", json={"role": beyond}).status_code == 422
    assert client.get(ORG_GROUPS).status_code == 403
    assert client.post(ORG_GROUPS, json={"group": "x", "role": "VIEWER"}).status_code == 403
    # Of another project it is not there, whoever asks.
    other = str(_new_project(people.admin).json()["id"])
    elsewhere = f"/api/v1/projects/{other}/groups/{role}"
    assert people.admin.patch(elsewhere, json={"role": "VIEWER"}).status_code == 404
    assert people.admin.delete(elsewhere).status_code == 404
    assert people.admin.delete(f"{ORG_GROUPS}/{role}").status_code == 404
    # And the database holds the same, whatever the API says.
    for in_project, given in ((project, "ORG_ADMIN"), (project, "GUEST"), (None, "PROJECT_ADMIN")):
        with pytest.raises(DBAPIError, match="ck_group_roles_role"):
            _as_owner(
                configured["org"],
                "INSERT INTO group_roles (organization_id, project_id, group_name, role) "
                "VALUES (:org, CAST(:project AS uuid), 'x', :role)",
                org=configured["org"],
                project=in_project,
                role=given,
            )


def _id(people: People, email: str) -> str:  # noqa: F811
    listed = people.admin.get("/api/v1/users").json()["items"]
    return next(str(it["id"]) for it in listed if it["email"] == email)


def test_closing_counts_whoever_a_group_lets_in(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    project = str(_new_project(people.admin).json()["id"])
    path, group = f"/api/v1/projects/{project}", _new("team")
    role = _give(people.admin, f"{path}/groups", group, "VIEWER")
    somebody = Somebody(configured["startUrl"])
    client = somebody.signs_in()
    before = people.admin.get(f"{path}/access").json()["loses"]
    somebody.signs_in(group)
    assert people.admin.get(f"{path}/access").json()["loses"] == before - 1
    _access(people.admin, project, "MEMBERS")
    try:
        assert client.get(path).status_code == 200
    finally:
        _access(people.admin, project, "ORGANIZATION")
        people.admin.delete(f"{path}/groups/{role}")


def test_a_group_of_another_provider_is_another_group(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group, path = _new("team"), f"/api/v1/projects/{project}"
    _give(people.admin, f"{path}/groups", group, "TESTER")
    client = Somebody(configured["startUrl"]).signs_in(group)
    settings = {
        "issuer": ISSUER,
        "clientId": "plimsoll-test-client",
        "clientSecret": "changed",
        "adminGroup": "plimsoll-admins",
        "allowedDomains": [DOMAIN],
    }
    provider = "/api/v1/identity-provider"
    # A new secret, or off and on again, is the same provider.
    assert people.admin.put(provider, json=settings).status_code == 200
    assert client.get(path).status_code == 200
    people.admin.delete(provider)
    assert people.admin.put(provider, json=settings).status_code == 200
    assert client.get(path).status_code == 200
    # As if they had been found at another one.
    _as_owner(configured["org"], "UPDATE user_groups SET issuer = 'https://before.example'")
    assert people.admin.put(provider, json=settings).status_code == 200
    assert client.get(path).status_code == 404
    assert people.admin.get(f"{path}/groups").json()["items"][0]["group"] == group


def test_how_many_are_in_a_group(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group, path = _new("team"), f"/api/v1/projects/{project}/groups"
    role = _give(people.admin, path, group, "VIEWER")

    def count() -> int:
        [found] = people.admin.get(path).json()["items"]
        return int(found["people"])

    assert count() == 0
    one, two = Somebody(configured["startUrl"]), Somebody(configured["startUrl"])
    one.signs_in(group)
    two.signs_in(group)
    assert count() == 2
    _last_seen(configured["org"], one.email, timedelta(days=31))
    assert count() == 1
    people.admin.post(f"/api/v1/users/{_id(people, two.email)}/deactivate")
    assert count() == 0
    assert people.admin.patch(f"{path}/{role}", json={"role": "TESTER"}).json()["people"] == 0


def test_the_groups_of_a_sign_in_are_shown_to_its_own_person(
    people: People,  # noqa: F811
    configured: dict[str, str],  # noqa: F811
) -> None:
    path, group = "/api/v1/auth/me/groups", _new("team")
    somebody = Somebody(configured["startUrl"])
    # Every one of them, though none has a role here.
    assert somebody.signs_in(group, "a").get(path).json() == {
        "singleSignOn": True,
        "groups": sorted(["a", group]),
        "leftOut": False,
    }
    other = Somebody(configured["startUrl"]).signs_in("b")
    assert group not in other.get(path).text
    assert somebody.signs_in(plimsoll_groups_as="left-out").get(path).json() == {
        "singleSignOn": True,
        "groups": None,
        "leftOut": True,
    }
    # Somebody with a password has none, and neither has a key.
    mine = people.admin.get(path).json()
    assert mine["groups"] is None and mine["leftOut"] is False
    key = people.admin.post("/api/v1/api-keys", json={"name": "k", "scopes": ["test.read"]}).json()
    answer = httpx.get(API_URL + path, headers={"Authorization": f"Bearer {key['secret']}"})
    assert answer.status_code == 403
    people.admin.delete(f"/api/v1/api-keys/{key['id']}")


def test_a_role_by_hand_can_be_taken_back(
    people: People,  # noqa: F811
    org_groups: None,
    configured: dict[str, str],  # noqa: F811
) -> None:
    group = _new("team")
    _give(people.admin, ORG_GROUPS, group, "TESTER")
    somebody = Somebody(configured["startUrl"])
    somebody.signs_in(group)
    path = f"/api/v1/users/{somebody.me['id']}"
    chosen = people.admin.patch(path, json={"orgRole": "PERFORMANCE_ENGINEER"}).json()
    assert (chosen["orgRole"], chosen["givenRole"]) == ("PERFORMANCE_ENGINEER",) * 2
    back = people.admin.patch(path, json={"orgRole": None}).json()
    assert (back["orgRole"], back["givenRole"]) == ("TESTER", None)
    assert back["groupsSeenAt"] is not None
    # Left out is a mistake and not the same as none.
    assert people.admin.patch(path, json={}).status_code == 422


def test_turning_it_off_says_whom_that_shuts_out(
    people: People,  # noqa: F811
    project: str,
    configured: dict[str, str],  # noqa: F811
) -> None:
    path = "/api/v1/identity-provider/turning-off"
    before = people.admin.get(path).json()
    assert before["administratorLeft"] is True
    group = _new("team")
    _give(people.admin, f"/api/v1/projects/{project}/groups", group, "VIEWER")
    somebody = Somebody(configured["startUrl"])
    somebody.signs_in(group)
    after = people.admin.get(path).json()
    assert after["shutOut"] == before["shutOut"] + 1
    assert after["rolesEnd"] == before["rolesEnd"] + 1
    assert somebody.client.get(path).status_code == 403


# In an organisation of its own, where nobody else is an administrator.


@pytest.fixture
def alone() -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    org, admin = _make_org_with_one_admin()
    yield org, admin
    _drop_org(org)


class Provider:
    issuer = "https://login.example"
    client_id = "plimsoll"
    allowed_domains = ("alone.example",)


async def _arrives(org: uuid.UUID, who: str, *groups: str) -> uuid.UUID:
    async with session_for_org(org, EVERYTHING) as session:
        found = await oidc.sign_in(
            session,
            org_id=org,
            identity=Identity(who, f"{who}-{org.hex[:8]}@alone.example", who, list(groups)),
            provider=Provider,
        )
    return found.user_id


async def _is(org: uuid.UUID, user_id: uuid.UUID) -> str:
    async with session_for_org(org, EVERYTHING) as session:
        row = await users_admin.get(session, user_id)
    assert row is not None
    return str(row.org_role)


async def _group(org: uuid.UUID, group: str, role: str, project: uuid.UUID | None = None) -> Any:
    async with session_for_org(org, EVERYTHING) as session:
        row = await repo.add(
            session, org_id=org, project_id=project, group=group, name=None, role=role
        )
    assert row is not None
    return row


async def _run(where: uuid.UUID, statement: str, /, **values: Any) -> None:
    async with session_for_org(where, EVERYTHING) as session:
        await session.execute(sa.text(statement), values)


async def test_the_last_administrator_stays_one_however_long_nobody_signs_in(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """Were administration to end with the thirty days, a provider that broke could never
    be mended: whoever may mend it has to sign in through it."""
    org, by_hand = alone
    await _group(org, "admins", "ORG_ADMIN")
    first, second = await _arrives(org, "first", "admins"), await _arrives(org, "second", "admins")
    old = "UPDATE user_groups SET seen_at = now() - CAST(:ago AS interval) WHERE user_id = :id"
    await _run(org, old, id=first, ago=timedelta(days=40))
    await _run(org, old, id=second, ago=timedelta(days=35))
    # While somebody has it by hand, nobody else needs it.
    assert [await _is(org, it) for it in (by_hand, first, second)] == [
        "ORG_ADMIN",
        "VIEWER",
        "VIEWER",
    ]
    await _run(org, "UPDATE users SET org_role = 'VIEWER' WHERE id = :id", id=by_hand)
    assert [await _is(org, it) for it in (first, second)] == ["VIEWER", "ORG_ADMIN"]
    await _run(org, "UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=second)
    assert await _is(org, first) == "ORG_ADMIN"


async def test_the_last_administrator_is_not_lowered_by_signing_in(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    org, by_hand = alone
    await _group(org, "admins", "ORG_ADMIN")
    boss = await _arrives(org, "boss", "admins")
    assert await _is(org, boss) == "ORG_ADMIN"
    await _run(org, "UPDATE users SET org_role = 'VIEWER' WHERE id = :id", id=by_hand)
    # Out of the group, and the only one.
    await _arrives(org, "boss")
    assert await _is(org, boss) == "ORG_ADMIN"
    # As soon as there is another, the group counts again.
    await _arrives(org, "next", "admins")
    await _arrives(org, "boss")
    assert await _is(org, boss) == "VIEWER"


async def test_whoever_takes_the_last_administration_away_keeps_it(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    org, by_hand = alone
    group = await _group(org, "admins", "ORG_ADMIN")
    boss = await _arrives(org, "boss", "admins")
    await _run(org, "UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=by_hand)
    asked = AccessClaims(user_id=boss, organization_id=org, role="ORG_ADMIN")
    async with session_for_org(org, EVERYTHING) as session:
        await groups_service.remove(session, asked, None, group.id)
    async with session_for_org(org, EVERYTHING) as session:
        row = await users_admin.get(session, boss)
    assert row is not None and (row.org_role, row.given_role) == ("ORG_ADMIN", "ORG_ADMIN")


async def test_an_administrator_without_a_password_is_not_left(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    org, by_hand = alone
    await _group(org, "admins", "ORG_ADMIN")
    await _arrives(org, "boss", "admins")
    for left in (True, False):
        async with session_for_org(org, EVERYTHING) as session:
            said = await identity_providers.without_it(session, limit=50)
        assert said.administrator_left is left
        assert (said.shut_out_names, said.roles_end_names) == (["boss"], ["boss"])
        await _run(org, "UPDATE users SET status = 'SUSPENDED' WHERE id = :id", id=by_hand)


async def test_nobody_comes_in_by_a_group_of_another_organisation(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    org, _ = alone
    other, _ = _make_org_with_one_admin()
    try:
        theirs = uuid.uuid4()
        await _run(
            other,
            "INSERT INTO projects (id, organization_id, name, project_key, access) "
            "VALUES (:id, :org, 'Theirs', 'THEIRS', 'MEMBERS')",
            id=theirs,
            org=other,
        )
        await _group(other, "team", "PROJECT_ADMIN", theirs)
        await _group(other, "admins", "ORG_ADMIN")
        await _group(org, "team", "VIEWER")
        somebody = await _arrives(org, "somebody", "team", "admins")
        assert await _is(org, somebody) == "VIEWER"
        for reach in (person(somebody), guest(somebody)):
            for where in (org, other):
                async with session_for_org(where, reach) as session:
                    assert await session.scalar(sa.text("SELECT count(*) FROM projects")) == 0
        # A row that joins the two is refused by its key, and one that is written for
        # somebody else's organisation by the policy.
        of_a_group = (
            "INSERT INTO group_roles (organization_id, project_id, group_name, role) "
            "VALUES (:org, :project, 'x', 'VIEWER')"
        )
        of_a_person = (
            "INSERT INTO user_groups (organization_id, user_id, group_name, issuer) "
            "VALUES (:org, :person, 'x', 'x')"
        )
        for match, where, whose in (
            ("fk_group_roles_project", org, org),
            ("row-level security", org, other),
        ):
            with pytest.raises(DBAPIError, match=match):
                await _run(where, of_a_group, org=whose, project=theirs)
        for match, where, whose in (
            ("fk_user_groups_user", other, other),
            ("row-level security", org, other),
        ):
            with pytest.raises(DBAPIError, match=match):
                await _run(where, of_a_person, org=whose, person=somebody)
        for view in ("group_roles", "user_groups", "people", "project_roles"):
            async with session_for_org(org, EVERYTHING) as session:
                seen = await session.scalar(
                    sa.text(f"SELECT count(*) FROM {view} WHERE organization_id = :o"),  # noqa: S608
                    {"o": other},
                )
            assert seen == 0, view
    finally:
        await _run(other, "DELETE FROM projects WHERE organization_id = :org", org=other)
        _drop_org(other)


async def test_only_groups_that_have_a_role_are_kept(alone: tuple[uuid.UUID, uuid.UUID]) -> None:
    org, _ = alone
    role = await _group(org, "team", "TESTER")

    async def kept() -> list[str]:
        async with session_for_org(org, EVERYTHING) as session:
            return list(await session.scalars(sa.text("SELECT group_name FROM user_groups")))

    # One no longer than another, and one that PostgreSQL could not hold at all.
    await _arrives(org, "somebody", "team", "Team", "team ", "the works council", "nul\x00")
    assert await kept() == ["team"]
    await _run(org, "DELETE FROM group_roles WHERE id = :id", id=role.id)
    assert await kept() == []


async def test_a_role_taken_during_a_sign_in_leaves_nobody_behind(
    alone: tuple[uuid.UUID, uuid.UUID],
) -> None:
    """Otherwise who was in the group would be found again when it is next given a role."""
    org, _ = alone
    role = await _group(org, "team", "TESTER")
    user_id = await _arrives(org, "somebody")
    async with session_for_org(org, EVERYTHING) as signing_in:
        await repo.confirm(
            signing_in, org_id=org, user_id=user_id, issuer="https://i", groups=["team"]
        )
        taking = asyncio.create_task(
            _run(org, "DELETE FROM group_roles WHERE id = :id", id=role.id)
        )
        await asyncio.sleep(0.5)
        assert not taking.done(), "it has to wait for the sign-in"
    await taking
    async with session_for_org(org, EVERYTHING) as session:
        assert await session.scalar(sa.text("SELECT count(*) FROM user_groups")) == 0
