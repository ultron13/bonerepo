from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class CredentialKind(StrEnum):
    GIT_TOKEN = "GIT_TOKEN"  # noqa: S105 - the name of a kind, not a secret
    GIT_SSH_KEY = "GIT_SSH_KEY"
    VARIABLE = "VARIABLE"


class CredentialCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    kind: CredentialKind
    # Write-only. No response model carries this field, and adding one would
    # break the guarantee that secrets are never returned by the API.
    secret: str = Field(min_length=1, max_length=65_536)
    # The Git host this may be sent to. Optional: left out, the first repository
    # the credential is attached to settles it.
    host: str | None = Field(default=None, max_length=255, pattern=r"^[a-z0-9.-]+$")
    # The one project that may use it. Left out, every project may.
    project_id: uuid.UUID | None = Field(default=None, alias="projectId")


class CredentialResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    name: str
    kind: CredentialKind
    # Null is every project.
    project_id: uuid.UUID | None = Field(serialization_alias="projectId")
    created_at: datetime = Field(serialization_alias="createdAt")
