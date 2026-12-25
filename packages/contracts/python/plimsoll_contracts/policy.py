from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from plimsoll_contracts.limits import Ceiling

# A class name, short or full, as JMeter saves it.
ElementName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.$]{0,254}$")]


class TargetPolicyUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # An empty list is valid and permits no runs. That is the safe state, not a
    # configuration error.
    allowlist: list[str]
    # Elements of a plan that Plimsoll refuses otherwise, by name. Left out, they
    # stay as they are.
    allowed_elements: list[ElementName] | None = Field(
        default=None, alias="allowedElements", max_length=100
    )
    # For the organisation as a whole. Left out, they stay as they are; null is
    # no limit.
    max_virtual_users: Ceiling | None = Field(default=None, alias="maxVirtualUsers")
    max_duration_seconds: Ceiling | None = Field(default=None, alias="maxDurationSeconds")
    # Whether a project that was given no targets has none, rather than all.
    projects_need_targets: bool = Field(default=False, alias="projectsNeedTargets")


class TargetPolicyResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    version: int
    allowlist: list[str]
    allowed_elements: list[str] = Field(default_factory=list, serialization_alias="allowedElements")
    max_virtual_users: int | None = Field(default=None, serialization_alias="maxVirtualUsers")
    max_duration_seconds: int | None = Field(default=None, serialization_alias="maxDurationSeconds")
    projects_need_targets: bool = Field(default=False, serialization_alias="projectsNeedTargets")
    created_at: datetime | None = Field(default=None, serialization_alias="createdAt")
