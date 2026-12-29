from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from plimsoll_contracts.scripts import GitRef


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    ALLOCATING = "ALLOCATING"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


TERMINAL_RUN_STATUSES = frozenset({RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED})


class GeneratorStatus(StrEnum):
    PENDING = "PENDING"
    PROVISIONED = "PROVISIONED"
    REGISTERED = "REGISTERED"
    FETCHING = "FETCHING"
    READY = "READY"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    # No heartbeat within the timeout. Capacity loss, never rescheduled.
    LOST = "LOST"


TERMINAL_GENERATOR_STATUSES = frozenset(
    {GeneratorStatus.COMPLETED, GeneratorStatus.FAILED, GeneratorStatus.LOST}
)


class RunsCancelled(BaseModel):
    # Those this request ended. None the second time it is asked.
    cancelled: list[uuid.UUID]
    # How many of the organisation go on, because whoever asked may not stop them.
    left: int = 0


class GeneratorView(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    ordinal: int
    status: GeneratorStatus
    assigned_users: int = Field(alias="assignedUsers")
    last_heartbeat: datetime | None = Field(alias="lastHeartbeat")
    # Why it failed, when it did.
    detail: str | None = None
    # How long it was looked at while it measured, for how much of that it was short of
    # processor, and what was added to its clock. Nothing until it has finished.
    watched_seconds: float | None = Field(default=None, alias="watchedSeconds")
    starved_seconds: float | None = Field(default=None, alias="starvedSeconds")
    clock_correction_seconds: float | None = Field(default=None, alias="clockCorrectionSeconds")


class RunStart(BaseModel):
    # Refused rather than ignored: a field that is misspelt would test
    # something else and call it a pass.
    model_config = ConfigDict(extra="forbid")

    # A branch, tag or full commit SHA, in place of the one the test names. The
    # test has to allow it.
    ref: GitRef | None = None
    # One user, once through the plan, to see that it works.
    check: bool = False


class RunResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    id: uuid.UUID
    project_id: uuid.UUID = Field(alias="projectId")
    performance_test_id: uuid.UUID = Field(alias="performanceTestId")
    # What they are called now. In a list only.
    test_name: str | None = Field(default=None, alias="testName")
    project_name: str | None = Field(default=None, alias="projectName")
    run_number: int = Field(alias="runNumber")
    status: RunStatus
    trigger_source: str = Field(alias="triggerSource")
    degraded: bool
    # One user, once through the plan. It says nothing about speed.
    check: bool = False
    started_at: datetime | None = Field(alias="startedAt")
    ended_at: datetime | None = Field(alias="endedAt")
    created_at: datetime = Field(alias="createdAt")
    configuration_snapshot: dict[str, Any] = Field(alias="configurationSnapshot")
    summary: dict[str, Any] | None = None
    # The run's overall verdict -- PASS, WARNING, FAIL, or
    # INCONCLUSIVE when the generators were the limit -- decided at
    # completion from merged data and the rules the run pinned. One word,
    # because this is what a list of runs filters on; the per-rule breakdown
    # is in `summary.sla`.
    sla_result: str | None = Field(default=None, alias="slaResult")


class RunStatusResponse(BaseModel):
    """Deliberately small: this is the endpoint a client polls."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    id: uuid.UUID
    status: RunStatus
    degraded: bool
    started_at: datetime | None = Field(alias="startedAt")
    ended_at: datetime | None = Field(alias="endedAt")
    generators: list[GeneratorView]
