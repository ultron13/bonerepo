from __future__ import annotations

import math
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from plimsoll_contracts import arrivals
from plimsoll_contracts.arrivals import MOST_STAGES, ArrivalStage
from plimsoll_contracts.scripts import GitRef


class SlaMetric(StrEnum):
    P50 = "p50"
    P90 = "p90"
    P95 = "p95"
    P99 = "p99"
    AVG = "avg"
    ERROR_RATE = "error_rate"
    THROUGHPUT = "throughput"


class SlaOperator(StrEnum):
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"


class SlaSeverity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"


LATENCY_METRICS = frozenset(
    {SlaMetric.P50, SlaMetric.P90, SlaMetric.P95, SlaMetric.P99, SlaMetric.AVG}
)
# What a threshold is multiplied by to be compared with what is measured:
# milliseconds, a ratio, and requests a second. The key "" is no unit at all.
LATENCY_UNITS = {"": 1.0, "ms": 1.0, "s": 1000.0}
RATIO_UNITS = {"": 1.0, "ratio": 1.0, "%": 0.01, "percent": 0.01}
RATE_UNITS = {"": 1.0, "rps": 1.0, "tps": 1.0, "req/s": 1.0, "/s": 1.0, "rpm": 1 / 60}


def unit_factor(metric: SlaMetric, unit: str | None) -> float | None:
    """None when the unit does not measure the metric."""
    if metric in LATENCY_METRICS:
        units = LATENCY_UNITS
    elif metric is SlaMetric.ERROR_RATE:
        units = RATIO_UNITS
    else:
        units = RATE_UNITS
    return units.get((unit or "").strip().lower())


# No plan that is worth a load test takes one user longer than this.
LONGEST_CHECK_SECONDS = 300


class WorkloadSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    virtual_users: int = Field(ge=1, alias="virtualUsers", serialization_alias="virtualUsers")
    duration_seconds: int = Field(
        ge=1, alias="durationSeconds", serialization_alias="durationSeconds"
    )
    ramp_up_seconds: int = Field(
        default=0, ge=0, alias="rampUpSeconds", serialization_alias="rampUpSeconds"
    )
    generator_pool_id: uuid.UUID = Field(
        alias="generatorPoolId", serialization_alias="generatorPoolId"
    )
    # What fraction of planned virtual users may be lost before the run is
    # failed rather than continued and marked degraded. A jsonb field on an
    # existing column, so no migration.
    max_capacity_loss_percent: int = Field(
        default=10,
        ge=0,
        le=100,
        alias="maxCapacityLossPercent",
        serialization_alias="maxCapacityLossPercent",
    )
    # A target that fails most of what it is sent is down, and more load is the
    # last thing it needs. On unless turned off, because the run nobody is
    # watching is the one that needs it. None is off: finding where a service
    # breaks is a fair thing to want.
    stop_on_errors_percent: int | None = Field(
        default=50,
        ge=1,
        le=99,
        alias="stopOnErrorsPercent",
        serialization_alias="stopOnErrorsPercent",
    )
    # In a row. Not under two metric windows, which is as fine as errors are
    # counted.
    stop_on_errors_seconds: int = Field(
        default=30,
        ge=10,
        le=3600,
        alias="stopOnErrorsSeconds",
        serialization_alias="stopOnErrorsSeconds",
    )
    # Whether starting a run may say which commit of the plan to use. Off unless
    # turned on: a plan reads the stored values it names, so whoever may choose
    # any commit may read them, and a pipeline's key is given neither that nor
    # the right to turn this on.
    allow_run_ref: bool = Field(
        default=False, alias="allowRunRef", serialization_alias="allowRunRef"
    )
    # Users who keep arriving, whether or not the target answers. With it, virtualUsers
    # is the most who may be under way at once, and the run is stopped above that.
    arrivals: list[ArrivalStage] | None = Field(default=None, min_length=1, max_length=MOST_STAGES)

    @model_validator(mode="after")
    def _ramp_fits(self) -> WorkloadSpec:
        if self.arrivals is not None:
            if arrivals.peak(self.arrivals) == 0:
                raise ValueError("arrivals: at least one stage needs a rate above nought")
            if (total := arrivals.duration(self.arrivals)) != self.duration_seconds:
                raise ValueError(
                    f"arrivals: the stages take {total} seconds and durationSeconds is "
                    f"{self.duration_seconds}; they must be the same"
                )
            # The stages say it already.
            self.ramp_up_seconds = arrivals.climb(self.arrivals)
        if self.ramp_up_seconds > self.duration_seconds:
            raise ValueError("rampUpSeconds cannot exceed durationSeconds")
        return self

    def for_a_check(self) -> WorkloadSpec:
        """One user, once. For no longer than the test itself: a plan that cannot be gone
        through in that time never is."""
        return self.model_copy(
            update={
                "virtual_users": 1,
                "duration_seconds": min(self.duration_seconds, LONGEST_CHECK_SECONDS),
                "ramp_up_seconds": 0,
                "arrivals": None,
                "stop_on_errors_percent": None,
            }
        )


class TestPlanSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    script_repo_id: uuid.UUID = Field(alias="scriptRepoId", serialization_alias="scriptRepoId")
    # NULL means the repository's default ref; a SHA pins exactly.
    pinned_ref: GitRef | None = Field(
        default=None, alias="pinnedRef", serialization_alias="pinnedRef"
    )
    virtual_users: int = Field(
        default=1, ge=1, alias="virtualUsers", serialization_alias="virtualUsers"
    )
    execution_order: int = Field(
        default=1, ge=1, alias="executionOrder", serialization_alias="executionOrder"
    )


class SlaRuleSpec(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    name: str = Field(min_length=1, max_length=255)
    metric: SlaMetric
    # A transaction name, or null for the run as a whole.
    entity: str | None = Field(default=None, max_length=255)
    operator: SlaOperator
    threshold: float
    unit: str | None = Field(default=None, max_length=50)
    severity: SlaSeverity = SlaSeverity.ERROR
    enabled: bool = True


def _measurable(rules: list[SlaRuleSpec] | None) -> list[SlaRuleSpec] | None:
    """Checked where a rule is written, not where it is read: a stored rule must
    stay readable, but a new one must mean something.

    "error_rate < 1" is refused because it is true of every run there has ever
    been. Whoever wrote it meant one per cent.
    """
    for rule in rules or []:
        if unit_factor(rule.metric, rule.unit) is None:
            raise ValueError(f"rule {rule.name!r}: {rule.unit!r} is not a unit of {rule.metric}")
        if not math.isfinite(rule.threshold) or rule.threshold < 0:
            raise ValueError(f"rule {rule.name!r}: the threshold must be a positive number")
        ratio = rule.threshold * (unit_factor(rule.metric, rule.unit) or 1)
        if rule.metric is SlaMetric.ERROR_RATE and ratio >= 1:
            raise ValueError(
                f"rule {rule.name!r}: an error rate is a ratio from 0 to 1; for a percentage "
                "set the unit to '%'"
            )
    return rules


SlaRules = Annotated[list[SlaRuleSpec], AfterValidator(_measurable)]


class TestCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    configuration: WorkloadSpec
    plans: list[TestPlanSpec] = Field(min_length=1)
    sla_rules: SlaRules = Field(default_factory=list, alias="slaRules")
    tags: list[str] = Field(default_factory=list)


class TestUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    # Required: an edit without the version it is based on cannot be checked
    # for a concurrent change.
    version: int
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    configuration: WorkloadSpec | None = None
    plans: list[TestPlanSpec] | None = Field(default=None, min_length=1)
    sla_rules: SlaRules | None = Field(default=None, alias="slaRules")
    tags: list[str] | None = None


class TestCopy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)


class TestResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    project_id: uuid.UUID = Field(serialization_alias="projectId")
    name: str
    description: str | None
    status: str
    configuration: WorkloadSpec
    plans: list[TestPlanSpec]
    sla_rules: list[SlaRuleSpec] = Field(serialization_alias="slaRules")
    tags: list[str]
    version: int
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")
