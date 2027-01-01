"""How long a refused sign-in takes says nothing about who has the address."""

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from plimsoll_api.repositories import users as user_repo
from plimsoll_api.services import auth


def _has(organization: str, opens: str | None = "theirs", status: str = "ACTIVE") -> Any:
    return SimpleNamespace(
        id=uuid.uuid4(),
        organization_slug=organization,
        organization_name=organization,
        password_hash=opens,
        status=status,
    )


@pytest.mark.parametrize(
    ("accounts", "closed", "organization"),
    [
        ([], 0, None),
        ([_has("one")], 0, None),
        ([_has("one"), _has("two")], 0, None),
        # Guessed at too often, and not looked at.
        ([_has("one"), _has("two")], 1, None),
        ([_has("one"), _has("two")], 0, "two"),
        ([_has("one"), _has("two")], 0, "three"),
        # Somebody who signs in elsewhere, and somebody who has left.
        ([_has("one", None), _has("two", status="DEACTIVATED")], 0, None),
    ],
)
@pytest.mark.parametrize("password", ["theirs", "a guess"])
async def test_a_password_is_held_against_as_many(
    monkeypatch: pytest.MonkeyPatch,
    accounts: list[Any],
    closed: int,
    organization: str | None,
    password: str,
) -> None:
    held = []

    async def found(*_: Any) -> list[Any]:
        return accounts

    async def verify(stored: str, given: str) -> bool:
        held.append(stored)
        return stored == given

    async def nothing(*_: Any) -> None:
        return None

    monkeypatch.setattr(user_repo, "accounts_of", found)
    monkeypatch.setattr(auth, "verify_password_async", verify)
    monkeypatch.setattr(auth, "record_success", nothing)
    shut = frozenset(str(row.id) for row in accounts[:closed])
    # Right or wrong, or right in both: what it comes to is not what is asked here.
    try:
        await auth._account(cast(Any, None), "a@example.com", password, organization, shut)
    except (auth.AuthenticationFailed, auth.WhichOrganisation):
        pass
    assert len(held) == auth.CHECKS
