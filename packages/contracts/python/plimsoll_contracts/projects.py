from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

# ORGANIZATION: whoever has a role in it. MEMBERS: its members, and the organisation's
# administrators.
ProjectAccess = Literal["ORGANIZATION", "MEMBERS"]
ProjectRole = Literal["PROJECT_ADMIN", "PERFORMANCE_ENGINEER", "TESTER", "VIEWER"]


class ProjectCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    project_key: str = Field(
        min_length=1, max_length=50, pattern=r"^[A-Z][A-Z0-9_]*$", alias="projectKey"
    )
    description: str | None = None
    environment: str | None = Field(default=None, max_length=50)
    tags: list[str] = Field(default_factory=list)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    environment: str | None = Field(default=None, max_length=50)
    tags: list[str] | None = None


class ProjectResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    name: str
    project_key: str = Field(serialization_alias="projectKey")
    description: str | None
    environment: str | None
    status: str
    access: ProjectAccess
    tags: list[str]
    # What whoever asks may do in it, so that a page offers that and no more. It is
    # decided again when they do it.
    permissions: list[str]
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class Member(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    user_id: uuid.UUID = Field(serialization_alias="userId")
    name: str
    email: str
    # The highest of what was given by hand and what their groups give. As it is stored:
    # one that is not known permits nothing.
    role: str
    # Null for somebody who is here only by a group. That cannot be changed or removed here.
    given_role: str | None = Field(serialization_alias="givenRole")
    groups: list[str]
    status: str
    created_at: datetime = Field(serialization_alias="createdAt")


class MemberCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    role: ProjectRole


class MemberUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: ProjectRole


class AccessInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    access: ProjectAccess


class GoesOn(BaseModel):
    kind: Literal["API_KEY", "WEBHOOK", "NOTIFICATION", "DESTINATION", "GITHUB"]
    # Null for a guest, who is not told what else the organisation has.
    name: str | None


class AccessChange(BaseModel):
    """Whether a project is open, and what closing it does."""

    model_config = ConfigDict(serialize_by_alias=True)

    access: ProjectAccess
    # Who sees it only because it is open: how many, and the first of their names.
    loses: int
    loses_names: list[str] = Field(serialization_alias="losesNames")
    # Tests whose schedule is somebody's who could no longer run them.
    schedules_stop: list[str] = Field(serialization_alias="schedulesStop")
    # What still reads or is sent its results.
    goes_on: list[GoesOn] = Field(serialization_alias="goesOn")
    # Secrets that its plans use and every other project's can too.
    shared_secrets: list[str] = Field(serialization_alias="sharedSecrets")
