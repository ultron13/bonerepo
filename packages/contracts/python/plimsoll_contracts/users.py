"""The people in an organisation, and what each of them may do."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from plimsoll_contracts.auth import SignsInWith

# The roles v0.1 issues. A Literal rather than free text, because a typo in a
# role name would otherwise create a user who holds nothing and looks fine.
# A guest holds nothing here, and sees only the projects they are a member of.
OrgRole = Literal["ORG_ADMIN", "PERFORMANCE_ENGINEER", "TESTER", "VIEWER", "GUEST"]
UserStatus = Literal["ACTIVE", "SUSPENDED"]


class UserInvite(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=255)
    org_role: OrgRole = Field(default="VIEWER", alias="orgRole")

    model_config = ConfigDict(populate_by_name=True)


class UserUpdate(BaseModel):
    # Null takes back what was given by hand: then their groups decide, or what everybody
    # is who signs in.
    org_role: OrgRole | None = Field(alias="orgRole")

    model_config = ConfigDict(populate_by_name=True)


class User(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: str
    email: str
    name: str
    # The highest of what was given by hand and what their groups give.
    org_role: OrgRole = Field(serialization_alias="orgRole")
    # Null for somebody who only signed in: nobody chose a role for them.
    given_role: OrgRole | None = Field(serialization_alias="givenRole")
    groups: list[str]
    # When a sign-in last said which groups they are in. A role from one ends 30 days later.
    groups_seen_at: datetime | None = Field(serialization_alias="groupsSeenAt")
    # When somebody came with this address whom the provider says is not them. An
    # administrator says which: `same-person` or `somebody-new`.
    other_at: datetime | None = Field(serialization_alias="otherAt")
    status: UserStatus
    signs_in_with: SignsInWith = Field(serialization_alias="signsInWith")
    created_at: datetime = Field(serialization_alias="createdAt")


class UserInvited(User):
    """The one response that carries a secret.

    Shown once, like an API key. The administrator passes it on, and it opens
    nothing until its owner has replaced it, at their first sign-in. Also the
    answer when somebody forgot theirs.
    """

    temporary_password: str = Field(serialization_alias="temporaryPassword")
