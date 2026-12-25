"""Where an organisation wants its results sent, besides here."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

DestinationKind = Literal["influxdb"]


class DestinationInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    kind: DestinationKind = "influxdb"
    # The address JMeter's own listener takes, so that it can be pasted.
    url: str = Field(min_length=1, max_length=2048)
    token: str | None = Field(default=None, min_length=1, max_length=4096)

    @field_validator("url")
    @classmethod
    def _writable(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("The address must begin with https://.")
        if parts.username or parts.password:
            raise ValueError("Leave the password out of the address, and give it as the token.")
        asked = parse_qs(parts.query)
        if parts.path.endswith("/api/v2/write"):
            if not asked.get("bucket"):
                raise ValueError(
                    "The address must say which bucket: /api/v2/write?org=...&bucket=..."
                )
        elif parts.path.endswith("/write"):
            if not asked.get("db"):
                raise ValueError("The address must say which database: /write?db=...")
        else:
            raise ValueError(
                "The address must be where InfluxDB takes writes: "
                "/api/v2/write?org=...&bucket=... or /write?db=..."
            )
        if {"p", "u", "token"} & asked.keys():
            raise ValueError("Leave the password out of the address, and give it as the token.")
        return value

    @field_validator("token")
    @classmethod
    def _sendable(cls, value: str | None) -> str | None:
        if value is not None and not (value.isascii() and value.isprintable()):
            raise ValueError("The token has characters that cannot be sent.")
        return value


class Destination(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    id: uuid.UUID
    name: str
    kind: DestinationKind
    url: str
    # Whether there is one. Never what it is.
    has_token: bool = Field(alias="hasToken")
    last_sent_at: datetime | None = Field(alias="lastSentAt")
    # Why the last attempt failed, or nothing if it worked.
    last_error: str | None = Field(alias="lastError")
    created_at: datetime = Field(alias="createdAt")
