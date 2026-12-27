"""What a check run found: one user, once through the plan, with what was sent and what
came back.

Written by an agent, which is outside the control plane's trust, and read by whoever may
read the run. So it has limits, and what keeps something secret is taken out before it
leaves the generator.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

# The file each check run leaves beside its results.
REPORT_NAME = "check.json"
MOST_STEPS = 200
MOST_BYTES = 8 * 1024 * 1024
LONGEST_TEXT = 8_000
MOST_PROBLEMS = 20
MOST_LOG_LINES = 30

_Line = Annotated[str, Field(max_length=1_000)]
_Text = Annotated[str, Field(max_length=LONGEST_TEXT)]


class CheckProblem(BaseModel):
    """An assertion that did not hold, in the engine's words: what it expected."""

    name: _Line
    message: _Text


class CheckStep(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    name: _Line
    ok: bool
    code: _Line = ""
    message: _Line = ""
    elapsed_ms: int = Field(default=0, ge=0, alias="elapsedMs")
    method: _Line = ""
    url: _Text = ""
    request_headers: _Text = Field(default="", alias="requestHeaders")
    request_body: _Text = Field(default="", alias="requestBody")
    response_headers: _Text = Field(default="", alias="responseHeaders")
    response_body: _Text = Field(default="", alias="responseBody")
    # Something above is longer than this holds.
    cut: bool = False
    problems: list[CheckProblem] = Field(default_factory=list, max_length=MOST_PROBLEMS)


class CheckReport(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    steps: list[CheckStep] = Field(default_factory=list, max_length=MOST_STEPS)
    # Of all there were, and not only the ones above.
    total: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    # Whether the user got to the end of the plan.
    finished: bool = True
    # Warnings and errors from the engine's own log. A script that breaks says it there.
    log: list[_Line] = Field(default_factory=list, max_length=MOST_LOG_LINES)
