"""Turning a verified identity into a session here.

The identity provider says who somebody is. This decides what that means in
this organisation, and the three decisions it makes are the ones worth stating:

* An address outside the provider's declared domains gets no account. A
  provider that has not said which domains it speaks for should not be able to
  create an account for any address at all -- otherwise a misconfigured or
  compromised provider mints accounts for addresses it has no business
  asserting.
* A deactivated user stays deactivated. Offboarding that a second sign-in route
  walks around is not offboarding, and this is exactly the route somebody would
  reach for after being removed.
* Group membership is authoritative on every sign-in, in both directions. A
  provider that has taken somebody out of a group has said something, and only
  honouring it in the granting direction would mean that groups give and
  nothing takes away.
* A provider that left the groups out has not said that there are none. Nobody's
  role changes on that, in either direction.
* A role that was given by hand stays, with one exception: administrators come
  from their group alone, when one is set.

What is kept is which groups somebody was found in. The role that follows from them is
worked out when it is asked for. See ADR-0015.

The last active administrator is still protected, because a group edit at the
provider must not be able to leave an organisation with nobody who can
administer it -- including nobody who can fix the provider configuration that
caused it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.repositories import groups, members, organizations, users_admin
from plimsoll_api.repositories import identity_providers as repo
from plimsoll_api.security.oidc import Identity, OidcError

ADMIN = "ORG_ADMIN"


@dataclass(frozen=True)
class SignedIn:
    user_id: uuid.UUID
    # What this sign-in gave and took, for the audit log. Not the groups it came from.
    changed: dict[str, Any]


def domain_permitted(email: str, allowed: list[str]) -> bool:
    if not allowed:
        return False
    domain = email.rsplit("@", 1)[-1].lower()
    return domain in {entry.lower().lstrip("@") for entry in allowed}


async def _held(session: AsyncSession, user_id: uuid.UUID) -> tuple[str, dict[uuid.UUID, str]]:
    person = await users_admin.get(session, user_id)
    assert person is not None
    return str(person.org_role), await members.roles_of(session, user_id)


def _difference(
    before: tuple[str, dict[uuid.UUID, str]], after: tuple[str, dict[uuid.UUID, str]]
) -> dict[str, Any]:
    changed: dict[str, Any] = {}
    if before[0] != after[0]:
        changed["orgRole"] = {"before": before[0], "after": after[0]}
    projects = {
        str(project): {"before": before[1].get(project), "after": after[1].get(project)}
        for project in sorted(before[1].keys() | after[1].keys())
        if before[1].get(project) != after[1].get(project)
    }
    if projects:
        changed["projects"] = projects
    return changed


async def _create(session: AsyncSession, org_id: uuid.UUID, identity: Identity) -> uuid.UUID:
    """No password is set, and none can be: the account has no local credential to guess,
    and `authenticate` already refuses a user whose password_hash is NULL."""
    try:
        row = await users_admin.insert(
            session,
            user_id=uuid.uuid4(),
            org_id=org_id,
            email=identity.email,
            name=identity.name,
            org_role=await organizations.sign_in_role(session),
            password_hash=None,
            by_hand=False,
        )
    except IntegrityError as exc:
        # In another organisation, or made by a second sign-in at this very moment.
        raise OidcError(
            "No account could be made for this address. Try once more, and then ask "
            "your administrator."
        ) from exc
    return uuid.UUID(str(row.id))


async def sign_in(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    identity: Identity,
    provider: Any,
) -> SignedIn:
    """Creates the user if this is their first sign-in, and notes their groups on every
    one."""
    if not domain_permitted(identity.email, list(provider.allowed_domains)):
        raise OidcError(
            f"This identity provider is not configured for addresses at "
            f"{identity.email.rsplit('@', 1)[-1]}."
        )

    existing = await repo.find_user_by_email(session, identity.email)
    if existing is None:
        user_id = await _create(session, org_id, identity)
    elif existing.status != "ACTIVE":
        raise OidcError("This account is not active.")
    else:
        user_id = uuid.UUID(str(existing.id))

    if identity.groups is None:
        return SignedIn(user_id, {})

    before = await _held(session, user_id)
    await groups.confirm(
        session, org_id=org_id, user_id=user_id, issuer=provider.issuer, groups=identity.groups
    )
    if (
        existing is not None
        and existing.given_role == ADMIN
        and await groups.administrators_come_from_one(session)
    ):
        # For somebody who is in it as well: what the group gives must end with the group.
        await users_admin.set_role(
            session, user_id, await organizations.sign_in_role(session), by_hand=False
        )
    if before[0] == ADMIN and await users_admin.count_active_admins(session) == 0:
        # They were the last. The sign-in still succeeds, with the role they had: refusing
        # it would lock out the one person able to correct the group.
        await users_admin.set_role(session, user_id, ADMIN)
    return SignedIn(user_id, _difference(before, await _held(session, user_id)))
