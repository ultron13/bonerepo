"""Keys for the things that are not people.

A pipeline cannot hold a password, and giving it one means a human credential
lives in CI for ever. A key is scoped to what that pipeline does, shown once,
and revocable without touching anyone's account.
"""

import os
import subprocess
import sys
import uuid

import httpx
import pytest
import sqlalchemy as sa

from plimsoll_api.db.reach import EVERYTHING
from plimsoll_api.db.session import session_for_org
from tests.integration.conftest import API_URL

pytestmark = pytest.mark.integration


def _create(client: httpx.Client, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": f"ci-{uuid.uuid4().hex[:8]}",
        # What a pipeline that starts runs actually needs, and nothing else.
        "scopes": ["project.read", "test.read", "test.execute"],
    }
    body.update(overrides)
    return dict(client.post("/api/v1/api-keys", json=body).json())


def _as_key(secret: str) -> httpx.Client:
    client = httpx.Client(base_url=API_URL, timeout=30)
    client.headers["Authorization"] = f"Bearer {secret}"
    return client


def test_a_key_is_shown_once_and_never_again(admin_client: httpx.Client) -> None:
    """Stored as a hash. A leaked key is revoked, not recovered."""
    created = _create(admin_client)
    assert str(created["secret"]).startswith("plim_")

    listed = admin_client.get("/api/v1/api-keys").json()["items"]
    mine = next(item for item in listed if item["id"] == created["id"])
    assert "secret" not in mine
    # The prefix is kept so a key can be recognised in a list without being usable.
    assert mine["prefix"] and mine["prefix"] in str(created["secret"])


def test_a_key_authenticates(admin_client: httpx.Client) -> None:
    created = _create(admin_client)
    with _as_key(str(created["secret"])) as client:
        assert client.get("/api/v1/projects?limit=1").status_code == 200


def test_a_key_is_confined_to_its_scopes(admin_client: httpx.Client) -> None:
    """The point of scopes: a pipeline that starts runs cannot rewrite the
    target policy, however the key leaks."""
    created = _create(admin_client, scopes=["test.read"])
    with _as_key(str(created["secret"])) as client:
        # Granted test.read and nothing else: a project listing is not its
        # business, and neither is the target policy.
        assert client.get("/api/v1/projects?limit=1").status_code == 403
        assert (
            client.put(
                "/api/v1/target-policy", json={"allowlist": ["evil.example.com"]}
            ).status_code
            == 403
        )


def test_an_unknown_key_is_refused() -> None:
    with _as_key("plim_live_" + "0" * 40) as client:
        assert client.get("/api/v1/projects?limit=1").status_code == 401


def test_a_revoked_key_stops_working(admin_client: httpx.Client) -> None:
    created = _create(admin_client)
    with _as_key(str(created["secret"])) as client:
        assert client.get("/api/v1/projects?limit=1").status_code == 200

    admin_client.delete(f"/api/v1/api-keys/{created['id']}")

    with _as_key(str(created["secret"])) as client:
        assert client.get("/api/v1/projects?limit=1").status_code == 401


def test_an_expired_key_stops_working(admin_client: httpx.Client) -> None:
    created = _create(admin_client, expiresInDays=0)
    with _as_key(str(created["secret"])) as client:
        assert client.get("/api/v1/projects?limit=1").status_code == 401


def test_using_a_key_records_when(admin_client: httpx.Client) -> None:
    """An operator auditing keys needs to know which are still in use before
    revoking one and breaking a pipeline nobody remembers owning."""
    created = _create(admin_client)
    with _as_key(str(created["secret"])) as client:
        client.get("/api/v1/projects?limit=1")

    listed = admin_client.get("/api/v1/api-keys").json()["items"]
    mine = next(item for item in listed if item["id"] == created["id"])
    assert mine["lastUsedAt"] is not None


def test_a_key_cannot_be_granted_more_than_its_creator_holds(
    viewer_client: httpx.Client,
) -> None:
    """Otherwise a key is a privilege-escalation tool: a viewer mints an
    administrator and the role system means nothing."""
    response = viewer_client.post(
        "/api/v1/api-keys", json={"name": "escalate", "scopes": ["admin.system"]}
    )
    assert response.status_code == 403


def test_creating_a_key_is_audited(admin_client: httpx.Client) -> None:
    created = _create(admin_client)
    entries = admin_client.get("/api/v1/audit-logs?action=api_key.created&limit=20").json()
    assert any(item["entityId"] == created["id"] for item in entries["items"])


def test_what_a_key_does_is_attributable_to_that_key(admin_client: httpx.Client) -> None:
    """Automation is the case that most needs a name against it.

    Nobody remembers what a pipeline did last March. An entry that records the
    action and no actor says something happened and refuses to say who, which
    is the one question an audit trail exists to answer -- and it is worse for
    a key than for a person, because there is no human memory to fall back on.
    """
    created = _create(admin_client, scopes=["project.read", "project.write"])
    key_id = str(created["id"])

    with _as_key(str(created["secret"])) as client:
        project = client.post(
            "/api/v1/projects",
            json={"name": "By a key", "projectKey": f"K{uuid.uuid4().hex[:8].upper()}"},
        ).json()

    entries = admin_client.get(f"/api/v1/audit-logs?entityId={project['id']}&limit=10").json()[
        "items"
    ]
    assert entries, "the key's action left no trace"

    entry = entries[0]
    assert entry["apiKeyId"] == key_id, entry
    # And no person is credited for something no person did.
    assert entry["userId"] is None, entry


def test_a_key_can_describe_itself_and_nothing_else(admin_client: httpx.Client) -> None:
    """What lets a pipeline warn before its key runs out. The narrowest key
    can ask, and it is told about itself only."""
    created = _create(admin_client, scopes=["test.read"], expiresInDays=365)
    with _as_key(str(created["secret"])) as client:
        answer = client.get("/api/v1/api-keys/current")
        assert answer.status_code == 200
        described = answer.json()
        assert client.get("/api/v1/api-keys").status_code == 403

    assert described["id"] == created["id"]
    assert described["expiresAt"] == created["expiresAt"]
    assert described["expiringSoon"] is False
    assert "secret" not in described


def test_a_person_is_not_a_key(admin_client: httpx.Client) -> None:
    assert admin_client.get("/api/v1/api-keys/current").status_code == 403


@pytest.fixture
async def aging_key(admin_client: httpx.Client, admin_org: uuid.UUID) -> dict[str, object]:
    """As if it had been made most of a year ago."""
    created = _create(admin_client, expiresInDays=365)
    async with session_for_org(admin_org, EVERYTHING) as session:
        await session.execute(
            sa.text(
                "UPDATE api_keys SET created_at = created_at - interval '350 days', "
                "expires_at = expires_at - interval '350 days' WHERE id = :id"
            ),
            {"id": created["id"]},
        )
    return created


def test_the_last_weeks_of_a_key_are_said_to_be_that(
    admin_client: httpx.Client, aging_key: dict[str, object]
) -> None:
    listed = admin_client.get("/api/v1/api-keys").json()["items"]
    assert next(item for item in listed if item["id"] == aging_key["id"])["expiringSoon"] is True
    with _as_key(str(aging_key["secret"])) as client:
        assert client.get("/api/v1/api-keys/current").json()["expiringSoon"] is True

    # And the command says so. The key is no reason for its exit code: there is
    # no such run.
    waited = subprocess.run(  # noqa: S603 -- our own command, our own arguments
        [sys.executable, "-m", "plimsoll_cli.main", "run", "wait", str(uuid.uuid4())],
        env={**os.environ, "PLIMSOLL_URL": API_URL, "PLIMSOLL_API_KEY": str(aging_key["secret"])},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert "expires in 14 days" in waited.stdout, waited.stdout + waited.stderr
    assert waited.returncode == 3


def _listed(client: httpx.Client, key: dict[str, object]) -> dict[str, object]:
    items = client.get("/api/v1/api-keys").json()["items"]
    return dict(next(item for item in items if item["id"] == key["id"]))


def test_a_key_outlasts_whoever_made_it_and_says_so(admin_client: httpx.Client) -> None:
    """A key keeps working for the pipeline that has it. What must not happen is that nobody
    can tell that it was made by somebody who is gone, and may have a copy."""
    invited = admin_client.post(
        "/api/v1/users",
        json={
            "email": f"maker-{uuid.uuid4().hex[:8]}@example.com",
            "name": "Maker",
            "orgRole": "ORG_ADMIN",
        },
    ).json()
    signed_in = httpx.post(
        f"{API_URL}/api/v1/auth/login",
        json={"email": invited["email"], "password": invited["temporaryPassword"]},
    ).json()
    with httpx.Client(
        base_url=API_URL, headers={"Authorization": f"Bearer {signed_in['accessToken']}"}
    ) as maker:
        key = _create(maker, scopes=["admin.system", "test.read"])
    with _as_key(str(key["secret"])) as with_it:
        # A key that a key made is the doing of whoever has the first one.
        second = _create(with_it, scopes=["test.read"])
    by = {"id": invited["id"], "name": "Maker", "active": True}
    assert _listed(admin_client, key)["createdBy"] == by
    assert _listed(admin_client, second)["createdBy"] == by

    admin_client.post(f"/api/v1/users/{invited['id']}/deactivate").raise_for_status()
    for one in (key, second):
        assert _listed(admin_client, one)["createdBy"] == {**by, "active": False}
        assert admin_client.delete(f"/api/v1/api-keys/{one['id']}").status_code == 204
    with _as_key(str(key["secret"])) as with_it:
        assert with_it.get("/api/v1/api-keys").status_code == 401
