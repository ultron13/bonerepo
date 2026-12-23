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


class RunMetricsResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    run_id: uuid.UUID = Field(alias="runId")
    total_samples: int = Field(alias="totalSamples")
    total_errors: int = Field(alias="totalErrors")
    transactions: list[TransactionSummary]
    # Every request together, percentiles included, from one merged histogram.
    # Absent when nothing was measured.
    overall: TransactionSummary | None = None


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
