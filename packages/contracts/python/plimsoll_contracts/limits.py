"""What a project may do, within what its organisation may."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

# What the column holds. Nobody means more.
Ceiling = Annotated[int, Field(ge=1, le=2_000_000_000)]


class ProjectLimits(BaseModel):
    """All of them at once: what is left out is no limit."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True, extra="forbid")

    # Null is every target the organisation permits. An empty list is none.
    targets: list[str] | None = Field(default=None, max_length=1000)
    # At once, over every run of the project that has not ended.
    max_virtual_users: Ceiling | None = Field(default=None, alias="maxVirtualUsers")
    max_duration_seconds: Ceiling | None = Field(default=None, alias="maxDurationSeconds")


class ProjectLimitsResponse(ProjectLimits):
    # What is left when both have had their say.
    effective_targets: list[str] = Field(alias="effectiveTargets")
    virtual_users_in_use: int = Field(alias="virtualUsersInUse")
