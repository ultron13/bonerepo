"""The agent wire protocol, defined once and imported by both ends.

The agent is the only component outside the control plane's trust boundary, so
every frame it sends is parsed into one of these before anything acts on it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# One number, because the two sides have to agree on it. After this long without
# contact the control plane gives the generator up, and the generator -- which
# can no longer be told to stop -- stops.
CONTROL_LOST_SECONDS = 60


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


class StateReport(BaseModel):
    type: Literal["state"] = "state"
    seq: int | None = None
    state: AgentState
    reason: str | None = None
    # How many it measured, said once they have all been sent. What arrived is
    # held against it before the run is judged.
    samples: int | None = Field(default=None, ge=0)


class Heartbeat(BaseModel):
    type: Literal["heartbeat"] = "heartbeat"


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


class HeartbeatAck(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    type: Literal["heartbeat_ack"] = "heartbeat_ack"
    desired_state: str = Field(serialization_alias="desiredState")
    command: Command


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
