"""Load asked for as a rate: how many new users arrive a second, and how that changes.

With a number of users, each waits for its answer before it asks again, so a target that
stalls is sent less just when it is worst. New users do not know of each other and keep
arriving. That is what makes a stall show.

One arrival goes through the plan once. A plan that makes one request each time is a rate
of requests; one that makes five sends five times as many.
"""

from __future__ import annotations

from itertools import pairwise

from pydantic import BaseModel, ConfigDict, Field

MOST_STAGES = 50
# More than one machine starts, and enough of a limit for a slip of the finger.
MOST_A_SECOND = 10_000


class ArrivalStage(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    seconds: int = Field(ge=1, le=604_800)
    per_second: float = Field(
        ge=0,
        le=MOST_A_SECOND,
        allow_inf_nan=False,
        alias="perSecond",
        serialization_alias="perSecond",
    )
    # Climbs or falls to its rate over the whole stage, from the one before it and at
    # first from nothing. Otherwise it is there at once.
    ramped: bool = False


def duration(stages: list[ArrivalStage]) -> int:
    return sum(stage.seconds for stage in stages)


def peak(stages: list[ArrivalStage]) -> float:
    return max(stage.per_second for stage in stages)


def climb(stages: list[ArrivalStage]) -> int:
    """How long it takes to reach a rate that then stays the same to the end, or nought
    if there is no such rate: steps and spikes have no steady part to judge apart."""
    first, *rest = stages
    level = bool(rest) and all(stage.per_second == first.per_second for stage in rest)
    return first.seconds if first.ramped and level else 0


def part(stages: list[ArrivalStage], share: float) -> list[ArrivalStage]:
    """What one generator of several sends."""
    return [stage.model_copy(update={"per_second": stage.per_second * share}) for stage in stages]


def described(stages: list[ArrivalStage]) -> str:
    """For a sentence: "50 a second", "10 to 200 a second in 4 stages"."""
    rates = [stage.per_second for stage in stages]
    # A climb to one rate is still one rate.
    if all(before == after for before, after in pairwise(rates)):
        return f"{rates[0]:g} a second"
    return f"{min(rates):g} to {max(rates):g} a second in {len(stages)} stages"
