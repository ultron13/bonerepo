"""API keys, as a caller sees them."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ApiKeyCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    # What the key may do. A key holds exactly these and nothing its creator's
    # role would otherwise add.
    scopes: list[str] = Field(min_length=1)
    expires_in_days: int | None = Field(default=None, ge=0, le=3650, alias="expiresInDays")
    # The only projects it reaches. Left out, it reaches all of them, and those to come.
    project_ids: list[uuid.UUID] | None = Field(
        default=None, min_length=1, max_length=100, alias="projectIds"
    )


class ApiKeyResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    name: str
    # Enough to recognise the key in a list, far too little to use.
    prefix: str
    scopes: list[str]
    # Null is every project.
    project_ids: list[uuid.UUID] | None = Field(serialization_alias="projectIds")
    last_used_at: datetime | None = Field(serialization_alias="lastUsedAt")
    expires_at: datetime | None = Field(serialization_alias="expiresAt")
    created_at: datetime = Field(serialization_alias="createdAt")
    # Decided here, so the web interface and the command warn on the same day.
    expiring_soon: bool = Field(serialization_alias="expiringSoon")


class ApiKeyMaker(BaseModel):
    """Who made a key. It goes on working when they are deactivated, so the list says so."""

    id: uuid.UUID
    name: str
    active: bool


class ApiKeyListed(ApiKeyResponse):
    # Whoever made it, or made the key that made it. Null when that was not written down.
    created_by: ApiKeyMaker | None = Field(serialization_alias="createdBy")


class ApiKeyCreated(ApiKeyResponse):
    """The one and only time the secret is returned.

    It is stored as a hash, so this response cannot be reproduced: a lost key
    is replaced, never recovered.
    """

    secret: str
