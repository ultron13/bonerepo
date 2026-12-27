from __future__ import annotations

import re
import uuid
from datetime import datetime
from enum import StrEnum
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator

ALLOWED_SCHEMES = ("http://", "https://", "ssh://", "git@")
# What `git check-ref-format` allows, narrowed to characters a branch, tag, or
# SHA really uses. A leading "-" would be read by git as an option.
REF_PATTERN = re.compile(r"^(?!-)(?!.*\.\.)[A-Za-z0-9._/@+-]+$")


def _relative_plan_path(value: str) -> str:
    if value.startswith(("/", "-")) or ".." in value.split("/") or "\\" in value:
        raise ValueError("a plan path is relative to the repository root")
    if any(ord(character) < 32 for character in value):
        raise ValueError("a plan path cannot contain control characters")
    return value


def _well_formed_ref(value: str) -> str:
    if not REF_PATTERN.match(value):
        raise ValueError("a ref must be a branch, tag, or commit name")
    return value


PlanPath = Annotated[str, Field(min_length=1, max_length=1024), AfterValidator(_relative_plan_path)]
GitRef = Annotated[str, Field(min_length=1, max_length=255), AfterValidator(_well_formed_ref)]


class ScriptRepoCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=255)
    repo_url: str = Field(min_length=1, alias="repoUrl")
    plan_path: PlanPath = Field(alias="planPath")
    default_ref: GitRef = Field(default="main", alias="defaultRef")
    credential_id: uuid.UUID | None = Field(default=None, alias="credentialId")
    # With which token results are shown on the commits they are about. None: nowhere.
    verdict_credential_id: uuid.UUID | None = Field(default=None, alias="verdictCredentialId")

    @field_validator("repo_url")
    @classmethod
    def _supported_scheme(cls, value: str) -> str:
        if not value.startswith(ALLOWED_SCHEMES):
            raise ValueError(
                "a repository URL must be http, https, or ssh; "
                "the control plane does not fetch local paths"
            )
        if any(character.isspace() or ord(character) < 32 for character in value):
            raise ValueError("a repository URL cannot contain whitespace")
        if "://" in value and urlsplit(value).password is not None:
            raise ValueError(
                "a repository URL cannot carry a password; store it as a credential instead"
            )
        return value


class ScriptRepoUpdate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    plan_path: PlanPath | None = Field(default=None, alias="planPath")
    default_ref: GitRef | None = Field(default=None, alias="defaultRef")
    credential_id: uuid.UUID | None = Field(default=None, alias="credentialId")
    verdict_credential_id: uuid.UUID | None = Field(default=None, alias="verdictCredentialId")


class ScriptRepoResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    project_id: uuid.UUID = Field(serialization_alias="projectId")
    name: str
    engine: str
    repo_url: str = Field(serialization_alias="repoUrl")
    default_ref: str = Field(serialization_alias="defaultRef")
    plan_path: str = Field(serialization_alias="planPath")
    credential_id: uuid.UUID | None = Field(serialization_alias="credentialId")
    verdict_credential_id: uuid.UUID | None = Field(serialization_alias="verdictCredentialId")
    # Why the last one did not arrive, and when one last did.
    verdict_error: str | None = Field(serialization_alias="verdictError")
    verdict_sent_at: datetime | None = Field(serialization_alias="verdictSentAt")
    status: str
    created_at: datetime = Field(serialization_alias="createdAt")
    updated_at: datetime = Field(serialization_alias="updatedAt")


class FindingSeverity(StrEnum):
    ERROR = "ERROR"
    WARNING = "WARNING"


class Finding(BaseModel):
    code: str
    severity: FindingSeverity
    message: str
    location: str | None = None


class PlanTargetResponse(BaseModel):
    scheme: str
    host: str
    port: int | None


class PlanSummaryResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    thread_groups: list[str] = Field(serialization_alias="threadGroups")
    transaction_controllers: list[str] = Field(serialization_alias="transactionControllers")
    timers: list[str]
    variables: list[str]
    data_files: list[str] = Field(serialization_alias="dataFiles")
    targets: list[PlanTargetResponse]


class PluginSummary(BaseModel):
    id: str
    version: str
    sha256: str


class VerifyReport(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    ok: bool
    commit_sha: str | None = Field(default=None, serialization_alias="commitSha")
    ref: str
    findings: list[Finding] = Field(default_factory=list)
    plan: PlanSummaryResponse | None = None
    plugins: list[PluginSummary] = Field(default_factory=list)


class ScriptVersionCreate(BaseModel):
    # Absent means the repository's default_ref.
    ref: GitRef | None = None


class ScriptVersionResponse(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    id: uuid.UUID
    script_repo_id: uuid.UUID = Field(serialization_alias="scriptRepoId")
    commit_sha: str = Field(serialization_alias="commitSha")
    plan_path: str = Field(serialization_alias="planPath")
    checksum: str | None
    # What the plan contained at this commit, stored when it was pinned so
    # preflight and the workload editor need not clone again.
    plan_summary: PlanSummaryResponse | None = Field(
        default=None, serialization_alias="planSummary"
    )
    resolved_at: datetime = Field(serialization_alias="resolvedAt")
