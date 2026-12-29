from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from plimsoll_contracts import host_keys as keys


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
    # For an SSH key: how the Git host shows itself, as lines of `known_hosts`. Left out,
    # what it shows the first time is remembered.
    host_keys: list[str] | None = Field(default=None, alias="hostKeys")

    @field_validator("host_keys")
    @classmethod
    def _readable(cls, value: list[str] | None) -> list[str] | None:
        return keys.read("\n".join(value)) or None if value else None

    @model_validator(mode="after")
    def _only_for_ssh(self) -> CredentialCreate:
        if self.host_keys and self.kind != CredentialKind.GIT_SSH_KEY:
            raise ValueError("only a Git SSH key has the keys of a host")
        return self


class CredentialResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    name: str
    kind: CredentialKind
    # Null is every project.
    project_id: uuid.UUID | None = Field(serialization_alias="projectId")
    # Fingerprints. Null when the host is not known yet, and for what is no SSH key.
    host_keys: list[str] | None = Field(serialization_alias="hostKeys")
    created_at: datetime = Field(serialization_alias="createdAt")
