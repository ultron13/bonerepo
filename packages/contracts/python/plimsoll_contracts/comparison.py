"""One run beside another."""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_TOLERANCE_PERCENT = 10


class Change(StrEnum):
    BETTER = "BETTER"
    SAME = "SAME"
    WORSE = "WORSE"
    # Too few requests to say anything, in one run or the other.
    TOO_FEW = "TOO_FEW"
    # Shown, and not judged: see `services/comparison.py` for which and why.
    NOT_JUDGED = "NOT_JUDGED"


class BaselineInput(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    run_id: uuid.UUID = Field(alias="runId")
    # How much worse is still the same, for response times and throughput.
    tolerance_percent: int = Field(
        default=DEFAULT_TOLERANCE_PERCENT, ge=1, le=100, alias="tolerancePercent"
    )
    # Whether a run that is worse fails, as if it had broken a limit.
    gate: bool = False


class Baseline(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    run_number: int = Field(alias="runNumber")
    tolerance_percent: int = Field(alias="tolerancePercent")
    gate: bool
    created_at: datetime = Field(alias="createdAt")


class ComparedMetric(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    metric: str
    # Milliseconds, a ratio, or requests a second, as everywhere else.
    baseline: float
    current: float
    # Relative, as a ratio. Absent when there was nothing to begin with.
    change: float | None
    verdict: Change


class ComparedTransaction(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    transaction: str
    controller: bool = False
    metrics: list[ComparedMetric]


class RunComparison(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    run_number: int = Field(alias="runNumber")
    baseline_run_id: uuid.UUID = Field(alias="baselineRunId")
    baseline_run_number: int = Field(alias="baselineRunNumber")
    tolerance_percent: int = Field(alias="tolerancePercent")
    # Both from when all their users had been started, and not from their beginnings.
    steady: bool = False
    verdict: Change
    overall: ComparedTransaction | None
    transactions: list[ComparedTransaction]
    # In one run and not in the other, which no percentage can say.
    missing: list[str]
    added: list[str]
    # What made it worse, in words. Empty otherwise.
    reasons: list[str] = Field(default_factory=list)
    # What makes the two less alike than they look.
    warnings: list[str]
