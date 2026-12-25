from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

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


class TargetPolicyResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    version: int
    allowlist: list[str]
    allowed_elements: list[str] = Field(default_factory=list, serialization_alias="allowedElements")
    created_at: datetime | None = Field(default=None, serialization_alias="createdAt")
