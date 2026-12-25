"""Tests that run by themselves, once or again and again."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class ScheduleInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    # Minute, hour, day of the month, month, day of the week.
    cron: str | None = Field(default=None, min_length=9, max_length=100)
    # Or once.
    at: AwareDatetime | None = None
    # What `cron` is read in: "Europe/Berlin" is nine in the morning there in
    # summer and in winter, which no fixed offset is.
    timezone: str = Field(default="UTC", min_length=1, max_length=64)

    @model_validator(mode="after")
    def _one_of_them(self) -> ScheduleInput:
        if (self.cron is None) == (self.at is None):
            raise ValueError("Give either cron or at.")
        return self


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class Schedule(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    id: uuid.UUID
    test_id: uuid.UUID = Field(alias="testId")
    cron: str | None
    at: datetime | None
    timezone: str
    enabled: bool
    # The next few, or none: it is off, or it was once and has been.
    upcoming: list[datetime]
    # Its runs are this person's, with what they may do on the day.
    runs_as: str = Field(alias="runsAs")
    last_run_id: uuid.UUID | None = Field(alias="lastRunId")
    # Why the last one did not start, or nothing if it did.
    last_error: str | None = Field(alias="lastError")
    last_error_at: datetime | None = Field(alias="lastErrorAt")
    created_at: datetime = Field(alias="createdAt")


class ScheduleList(BaseModel):
    items: list[Schedule]
