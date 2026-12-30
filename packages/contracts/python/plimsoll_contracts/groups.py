"""Which role a group of the identity provider has here."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from plimsoll_contracts.projects import ProjectRole
from plimsoll_contracts.users import OrgRole

# Exactly as the provider sends it: some send ids, and some a path with a slash in front.
GroupName = Annotated[str, StringConstraints(min_length=1, max_length=256, pattern=r"^[^\x00]+$")]
# What people read beside an id.
DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=255, pattern=r"^[^\x00]+$"),
]


class ProjectGroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: GroupName
    name: DisplayName | None = None
    role: ProjectRole


class ProjectGroupUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DisplayName | None = None
    role: ProjectRole | None = None


class OrganizationGroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group: GroupName
    name: DisplayName | None = None
    role: OrgRole


class OrganizationGroupUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: DisplayName | None = None
    role: OrgRole | None = None


class GroupRole(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    group: str
    name: str | None
    role: str
    # Who is in it by a sign-in of the last thirty days. None can mean that it is written
    # otherwise at the provider.
    people: int
    created_at: datetime = Field(serialization_alias="createdAt")


class OwnGroups(BaseModel):
    """The groups in somebody's own last sign-in, to copy one from. Nobody else is shown
    them, and they are kept for an hour."""

    model_config = ConfigDict(serialize_by_alias=True)

    # Whether the organisation has a provider at all.
    single_sign_on: bool = Field(serialization_alias="singleSignOn")
    # Null when there was no sign-in through the provider in the last hour.
    groups: list[str] | None
    # The provider said that there are too many to send.
    left_out: bool = Field(serialization_alias="leftOut")
