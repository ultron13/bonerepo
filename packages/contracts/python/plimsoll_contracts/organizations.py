"""Bringing a tenant into being."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from plimsoll_contracts.projects import ProjectAccess

# The slug is what somebody types to reach their identity provider, so it has
# to survive a URL and be readable in one.
SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class OrganizationCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=63)
    admin_email: EmailStr = Field(alias="adminEmail")
    admin_name: str = Field(min_length=1, max_length=255, alias="adminName")

    @field_validator("slug")
    @classmethod
    def _readable_in_a_url(cls, value: str) -> str:
        lowered = value.strip().lower()
        if not SLUG.match(lowered):
            raise ValueError(
                "A slug is lower-case letters, digits and hyphens, and neither "
                "starts nor ends with a hyphen."
            )
        return lowered


class OrganizationCreated(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: str
    name: str
    slug: str
    admin_email: str = Field(serialization_alias="adminEmail")
    # Shown once. There is no path that returns it again.
    admin_temporary_password: str = Field(serialization_alias="adminTemporaryPassword")


class OrganizationSettings(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True, extra="forbid")

    # Who sees a project when it is made. Those that are here already stay as they are.
    new_projects: ProjectAccess = Field(alias="newProjects")
    # What somebody is who signs in, and whom neither a person nor a group gave a role. A
    # guest sees no open project. Left out, it stays as it is.
    sign_in_role: Literal["VIEWER", "GUEST"] | None = Field(default=None, alias="signInRole")
    # After how many hours whoever came by single sign-on has to do so again. Left out, or
    # what it is already, it stays as it is: 12 once a group has a role, and else 336.
    sign_in_hours: int | None = Field(default=None, ge=1, le=336, alias="signInHours")
