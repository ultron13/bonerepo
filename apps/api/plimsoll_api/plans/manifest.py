"""plimsoll.yaml -- the tester-owned half of the contract.

Two rules are enforced here rather than left to review: variables are names and
never values, and a plugin pins both a version and a checksum. An unpinned
plugin is a supply-chain hole and an unreproducible run.
"""

from __future__ import annotations

from typing import Any

import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

SUPPORTED_VERSION = 1
MAX_MANIFEST_BYTES = 64 * 1024
SHARED = "shared"


class ManifestError(Exception):
    """The manifest is malformed, unsupported, or breaks a contract rule."""


class _Loader(yaml.SafeLoader):
    """Refuses aliases. A few hundred bytes of nested ones describe gigabytes,
    and a manifest has no use for them."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.events.AliasEvent):  # type: ignore[no-untyped-call]
            raise ManifestError("The manifest uses a YAML alias, which is not supported.")
        return super().compose_node(parent, index)


class ManifestData(BaseModel):
    path: str = Field(min_length=1)
    # partitioned and unique ship with the v0.2 workload work.
    distribution: str = SHARED


class ManifestPlan(BaseModel):
    path: str = Field(min_length=1)
    data: list[ManifestData] = Field(default_factory=list)
    variables: list[str] = Field(default_factory=list)

    @field_validator("variables", mode="before")
    @classmethod
    def _names_only(cls, value: Any) -> Any:
        if not isinstance(value, list):
            return value
        for entry in value:
            if isinstance(entry, dict):
                named = ", ".join(str(key) for key in entry)
                raise ValueError(
                    f"variable {named} carries a value; manifests declare names only, "
                    "and values resolve from the platform's secret store at run start"
                )
        return value


class ManifestPlugin(BaseModel):
    id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    sha256: str = Field(min_length=1)


class Manifest(BaseModel):
    version: int
    engine: str = "jmeter"
    jmeter_version: str | None = None
    plugins: list[ManifestPlugin] = Field(default_factory=list)
    plans: list[ManifestPlan] = Field(default_factory=list)


def _readable(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}" for error in exc.errors()
    )


def parse_manifest(text: str) -> Manifest:
    try:
        if len(text) > MAX_MANIFEST_BYTES:
            raise ManifestError("The manifest is larger than 64 KiB.")
        document = yaml.load(text, Loader=_Loader)  # noqa: S506 - a SafeLoader subclass
    except (yaml.YAMLError, RecursionError) as exc:
        # The position, never the text: the parser's own message quotes the file.
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
        raise ManifestError(f"The manifest is not valid YAML{where}.") from exc

    if not isinstance(document, dict):
        raise ManifestError("The manifest must be a mapping.")
    if document.get("version") != SUPPORTED_VERSION:
        raise ManifestError(
            f"This Plimsoll understands manifest schema version {SUPPORTED_VERSION}; "
            "the manifest declares something else."
        )

    payload = dict(document)
    jmeter = payload.pop("jmeter", None)
    if isinstance(jmeter, dict):
        payload["jmeter_version"] = jmeter.get("version")

    try:
        return Manifest.model_validate(payload)
    except ValidationError as exc:
        raise ManifestError(_readable(exc)) from exc
