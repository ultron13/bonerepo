"""Telling people how a run ended, where they already talk."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

EMAIL = re.compile(r"^[^@\s,;<>\"']{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,63}$")
MOST_RECIPIENTS = 20


class ChannelKind(StrEnum):
    SLACK = "slack"
    TEAMS = "teams"
    EMAIL = "email"


class Tell(StrEnum):
    # A broken limit, a run that could not run, one that proved nothing.
    PROBLEMS = "PROBLEMS"
    EVERYTHING = "EVERYTHING"


# Where each kind lives. A webhook anywhere else is what webhooks are for, with a
# signature and a check of the address.
HOSTS = {
    ChannelKind.SLACK: ("hooks.slack.com",),
    # Workflows. Microsoft withdrew the connectors at webhook.office.com.
    ChannelKind.TEAMS: (".logic.azure.com", ".api.powerplatform.com"),
}


def _is_at(host: str, places: tuple[str, ...]) -> bool:
    return any(host.endswith(place) if place[0] == "." else host == place for place in places)


class ChannelInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    kind: ChannelKind
    # The webhook's address, or email addresses separated by commas.
    target: str = Field(min_length=1, max_length=4096)
    # Every project's runs, when there is none.
    project_id: uuid.UUID | None = Field(default=None, alias="projectId")
    tell: Tell = Tell.PROBLEMS

    @model_validator(mode="after")
    def _belongs_to_its_kind(self) -> ChannelInput:
        if self.kind is ChannelKind.EMAIL:
            people = recipients(self.target)
            if not people or not all(EMAIL.match(person) for person in people):
                raise ValueError("Give email addresses, separated by commas.")
            if len(people) > MOST_RECIPIENTS:
                raise ValueError(f"At most {MOST_RECIPIENTS} addresses. Use a mailing list.")
            return self
        parts = urlsplit(self.target.strip())
        if parts.scheme != "https" or not _is_at((parts.hostname or "").lower(), HOSTS[self.kind]):
            where = {
                ChannelKind.SLACK: "Slack gives: https://hooks.slack.com/services/...",
                ChannelKind.TEAMS: "Teams gives, from a workflow that posts to a channel",
            }[self.kind]
            raise ValueError(f"The address must be the one that {where}.")
        if parts.username or parts.password:
            raise ValueError("The address has a user name in it, and none belongs there.")
        return self


def recipients(target: str) -> list[str]:
    return [part.strip() for part in target.split(",") if part.strip()]


class Channel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    id: uuid.UUID
    name: str
    kind: ChannelKind
    # Enough to know it by. The address of a webhook is a key to it, and is not shown.
    shown: str
    project_id: uuid.UUID | None = Field(alias="projectId")
    tell: Tell
    last_sent_at: datetime | None = Field(alias="lastSentAt")
    # Why the last one did not arrive, or nothing if it did.
    last_error: str | None = Field(alias="lastError")
    created_at: datetime = Field(alias="createdAt")
