"""What a run measured, as the interface sees it.

Percentiles appear here as numbers, but they are derived on read from merged
sketches -- never stored, never averaged. See ADR-0004.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class TransactionSummary(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    transaction: str
    count: int
    error_count: int = Field(alias="errorCount")
    error_rate: float = Field(alias="errorRate")
    min: int
    max: int
    mean: float
    p50: int
    p90: int
    p95: int
    p99: int
    # Samples per second over the window span this transaction was observed in.
    throughput: float
    # A JMeter transaction controller: the time a group of requests took
    # together, reported beside those requests rather than instead of them.
    controller: bool = False


class SteadyPart(BaseModel):
    """What was measured once every user had been started."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    began_at: datetime = Field(alias="beganAt")
    # From the first request of the run until then.
    left_out_seconds: float = Field(alias="leftOutSeconds")
    # Not all of them. One that is made nearly only while users are being added, as
    # signing in often is, has nothing to say here and is judged over the whole run.
    transactions: list[TransactionSummary]
    overall: TransactionSummary
    # False when so few requests are in it that a handful would have decided for all the
    # others. Limits are then held against the whole run.
    judged: bool = True


class RunMetricsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    total_samples: int = Field(alias="totalSamples")
    total_errors: int = Field(alias="totalErrors")
    transactions: list[TransactionSummary]
    # Every request together, percentiles included, from one merged histogram.
    # Absent when nothing was measured.
    overall: TransactionSummary | None = None
    # What limits and baselines are held against, unless it says that it is too little.
    # Everything above is the whole run.
    # Absent when the users were all there from the start, or never.
    steady: SteadyPart | None = None

    def judged(self) -> RunMetricsResponse:
        """The same, with the steady part's figures wherever it has any."""
        if self.steady is None or not self.steady.judged:
            return self
        steady = {item.transaction: item for item in self.steady.transactions}
        return self.model_copy(
            update={
                "transactions": [steady.get(item.transaction, item) for item in self.transactions],
                "overall": self.steady.overall,
            }
        )


class TimelinePoint(BaseModel):
    """One stretch of a run. The percentiles and the error rate are absent when nothing
    came back in it, which is not the same as nought."""

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    at: datetime
    requests: int
    errors: int
    error_rate: float | None = Field(alias="errorRate")
    throughput: float
    p50: int | None
    p95: int | None
    p99: int | None
    # Of the whole run, whichever transaction this is of. Absent when its generators
    # are from before they said.
    users: int | None


class RunTimeline(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    # How long a stretch is. The same from the first look at a run to the last.
    step_seconds: int = Field(alias="stepSeconds")
    # Null for all requests together.
    transaction: str | None
    # Those that can be asked for: the busiest, in a plan with a great many.
    transactions: list[str]
    points: list[TimelinePoint]


class ErrorGroup(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    fingerprint: str
    error_code: str | None = Field(alias="errorCode")
    message: str | None
    transaction: str | None
    count: int
    first_seen: datetime = Field(alias="firstSeen")
    last_seen: datetime = Field(alias="lastSeen")
    # One readable occurrence: a count with no example is a number an operator
    # cannot act on.
    sample: str | None = None


class RunErrorsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    total: int
    items: list[ErrorGroup]
