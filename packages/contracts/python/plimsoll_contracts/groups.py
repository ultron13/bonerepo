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
    created_at: datetime = Field(serialization_alias="createdAt")
