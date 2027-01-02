"""The agent wire protocol, defined once and imported by both ends.

The agent is the only component outside the control plane's trust boundary, so
every frame it sends is parsed into one of these before anything acts on it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.data import SharedOut

# One number, because the two sides have to agree on it. After this long without
# contact the control plane gives the generator up, and the generator -- which
# can no longer be told to stop -- stops.
CONTROL_LOST_SECONDS = 60
# In `Register.supports`: shares out data files.
SHARES_DATA = "shares-data"
# Hands its engine a rate of arrivals, and holds the most who may be under way.
SENDS_ARRIVALS = "sends-arrivals"
# Takes one user through the plan once, and reports what was said.
CHECKS_PLANS = "checks-plans"


class AgentState(StrEnum):
    STARTING = "STARTING"
    FETCHING = "FETCHING"
    READY = "READY"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Command(StrEnum):
    WAIT = "WAIT"
    START = "START"
    STOP = "STOP"
    CANCEL = "CANCEL"


class Register(BaseModel):
    type: Literal["register"] = "register"
    ordinal: int
    version: str
    # What it does beyond the first version. A generator that lacks something the run
    # needs is refused: it would do without, and say nothing.
    supports: list[str] = Field(default_factory=list)


# A generator that was short of the processor all day says so in few words.
MOST_STRETCHES = 20
# Seconds since 1970, until 2100. What is outside is not a time.
_Moment = Annotated[float, Field(ge=0, le=4_102_444_800, allow_inf_nan=False)]
_Seconds = Annotated[float, Field(ge=0, le=31_536_000, allow_inf_nan=False)]
_Share = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Stretch(BaseModel):
    """A time in which a generator was held back, and the worst of it."""

    began: _Moment
    ended: _Moment
    # Of what it may use, of all moments, and of the time.
    cpu: _Share
    held: _Share
    waited: _Share = 0


class GeneratorHealth(BaseModel):
    """How the generator itself was, so that nobody blames a target for it."""

    # Nought where the kernel does not say: nothing is known, which is not "fine".
    watched_seconds: _Seconds = 0
    starved_seconds: _Seconds = 0
    stretches: list[Stretch] = Field(default_factory=list, max_length=MOST_STRETCHES)
    # Added to every time it measured, and how far its clock moved after that.
    clock_correction: float = Field(default=0, allow_inf_nan=False)
    clock_moved: _Share = 0
    # When the first request of its load began, on the control plane's clock.
    first_request: _Moment | None = None
    # How long the engine was there. None from a generator older than this.
    loaded_seconds: _Seconds | None = None
    # And when it was gone, on that clock.
    load_over: _Moment | None = None
    # Of a rate: how many users were to arrive, and how many did in time. Nought where no
    # rate was asked for, or the run did not get to its end.
    arrivals_planned: int = Field(default=0, ge=0)
    arrivals_made: int = Field(default=0, ge=0)
    # The engine had to be ended by force, long after the load was over, while users still
    # waited for an answer. What they waited for is in no result.
    unanswered: bool = False


class StateReport(BaseModel):
    type: Literal["state"] = "state"
    seq: int | None = None
    state: AgentState
    reason: str | None = None
    # How many it measured, said once they have all been sent. What arrived is
    # held against it before the run is judged.
    samples: int | None = Field(default=None, ge=0)
    health: GeneratorHealth | None = None


class Heartbeat(BaseModel):
    type: Literal["heartbeat"] = "heartbeat"
    # Handed back as it is, so that an answer is held against its own question.
    sent: float | None = Field(default=None, allow_inf_nan=False)


class Registered(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    type: Literal["registered"] = "registered"
    desired_state: str = Field(serialization_alias="desiredState")
    command: Command
    # Everything the agent needs that is not in the bundle.
    assigned_users: int = Field(serialization_alias="assignedUsers")
    duration_seconds: int = Field(serialization_alias="durationSeconds")
    ramp_up_seconds: int = Field(serialization_alias="rampUpSeconds")
    plan_path: str = Field(default="", serialization_alias="planPath")
    # Signed per registration rather than stored: a presigned URL expires and
    # configuration does not.
    bundle_url: str = Field(default="", serialization_alias="bundleUrl")
    bundle_sha256: str = Field(default="", serialization_alias="bundleSha256")
    allowlist: list[str] = Field(default_factory=list)
    allowed_elements: list[str] = Field(default_factory=list, serialization_alias="allowedElements")
    # Names to values, for the variables the plan references. In memory only.
    variables: dict[str, str] = Field(default_factory=dict)
    # Data files that are shared out, and what this generator is of the whole.
    shared_out: list[SharedOut] = Field(default_factory=list, serialization_alias="sharedOut")
    generators: int = 1
    first_user: int = Field(default=0, serialization_alias="firstUser")
    total_users: int = Field(default=0, serialization_alias="totalUsers")
    # What this generator sends of the whole, when a rate was asked for.
    arrivals: list[ArrivalStage] = Field(default_factory=list)
    # One user, once, and no load.
    check: bool = False
    # What time it is here.
    server_time: float | None = Field(default=None, serialization_alias="serverTime")


class HeartbeatAck(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    type: Literal["heartbeat_ack"] = "heartbeat_ack"
    desired_state: str = Field(serialization_alias="desiredState")
    command: Command
    sent: float | None = None
    server_time: float | None = Field(default=None, serialization_alias="serverTime")


class CommandFrame(BaseModel):
    type: Literal["command"] = "command"
    command: Command


class Accepted(BaseModel):
    type: Literal["accepted"] = "accepted"
    # Echoes the frame's own number, so the sender knows which one arrived and
    # can send the rest again after a reconnection.
    seq: int | None = None


class MetricsFrame(BaseModel):
    """Closed windows, on their way to the ingestion stream.

    The agent has no broker credential and must not gain one: it reaches the
    control plane over the socket it already holds, and the API publishes on
    its behalf with the organisation taken from the token.
    """

    type: Literal["metrics"] = "metrics"
    seq: int | None = None
    windows: list[dict[str, str]]


class ErrorsFrame(BaseModel):
    """Failures already grouped by the generator that saw them."""

    type: Literal["errors"] = "errors"
    seq: int | None = None
    groups: list[dict[str, str]]


class ArtifactUrlRequest(BaseModel):
    type: Literal["artifact_url_request"] = "artifact_url_request"
    name: str


class ArtifactUrl(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    type: Literal["artifact_url"] = "artifact_url"
    name: str
    url: str
    # To be sent with it. Azure refuses an upload that does not say what kind it is.
    headers: dict[str, str] = Field(default_factory=dict)
