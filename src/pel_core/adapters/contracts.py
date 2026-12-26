"""Adapter contracts (blueprint 12.1-12.3) as concrete Pydantic models.

A manifest is a reviewed, versioned description of one application. It is never scraped from a
web page and executed: it names a deployment *profile* by id, never a command, and it may not
allow user-supplied commands, custom nodes or open networking.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import Field, HttpUrl, model_validator

from pel_core.schemas import Contract
from pel_core.schemas.capability import CapabilityName
from pel_core.schemas.release import ReleaseFormat

AppId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{1,63}$")]
ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]{1,63}$")]


class Platform(Contract):
    architecture: Literal["aarch64"]
    accelerator: Literal["nvidia_gb10", "none"]


class Runtime(Contract):
    type: Literal["mock", "container", "http_service"]
    profile: ProfileId
    """A reviewed deployment profile in this repository (for example deploy/model-profiles/...)."""
    image_digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")] | None = None

    @model_validator(mode="after")
    def _containers_are_pinned(self) -> Self:
        if self.type == "container" and self.image_digest is None:
            raise ValueError("a container runtime must pin its image by digest")
        return self


class Lifecycle(Contract):
    startup_mode: Literal["on_demand", "always"] = "on_demand"
    startup_timeout_seconds: Annotated[int, Field(ge=1, le=3600)] = 300
    idle_timeout_seconds: Annotated[int, Field(ge=10, le=86_400)] = 600
    max_restarts: Annotated[int, Field(ge=0, le=5)] = 2


class Health(Contract):
    method: Literal["GET"] = "GET"
    path: Annotated[str, Field(pattern=r"^/[A-Za-z0-9/_.-]{0,127}$")]


class CapabilityBinding(Contract):
    name: CapabilityName
    """The public capability the gateway exposes."""
    operation: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.]{1,63}$")]
    """The adapter's internal operation that implements it."""


class Security(Contract):
    network_mode: Literal["none", "restricted"]
    allow_user_supplied_commands: Literal[False] = False
    allow_custom_nodes: Literal[False] = False
    approved_workflows_only: Literal[True] = True


class Resources(Contract):
    memory_gib: Annotated[float, Field(ge=0, le=128)]
    peak_memory_gib: Annotated[float, Field(ge=0, le=128)]
    measured: bool
    """False until a measurement on this Spark replaced the estimate (MODEL_SELECTION.md)."""

    @model_validator(mode="after")
    def _peak_covers_steady(self) -> Self:
        if self.peak_memory_gib < self.memory_gib:
            raise ValueError("peak memory below steady memory")
        return self


DataLabel = Literal["L0", "L1", "L2", "L3", "L4"]
_LABEL_ORDER = ("L0", "L1", "L2", "L3", "L4")
MAX_APPLICATION_LABEL = "L2"
"""No model or media application receives content above L2 (ADR-0040): the jobs enforce it,
and a manifest may not claim more."""


class DataHandling(Contract):
    """What an application may receive and how its results may leave (ADR-0040)."""

    model_config = Contract.model_config | {"strict": False}  # TOML gives a list, not a set

    max_input_label: DataLabel
    release: Annotated[frozenset[ReleaseFormat], Field(min_length=1)]
    """The release formats its tools may use; covers every bound tool's ``release_formats``."""
    outputs: Literal["inherit"] = "inherit"
    """Results carry the highest label of their inputs."""

    @model_validator(mode="after")
    def _ceiling(self) -> Self:
        if _LABEL_ORDER.index(self.max_input_label) > _LABEL_ORDER.index(MAX_APPLICATION_LABEL):
            raise ValueError("an application may not receive data above L2")
        return self


class SettingRef(Contract):
    """A non-secret setting, by environment variable name only."""

    name: Annotated[str, Field(pattern=r"^PEL_[A-Z0-9_]{2,62}$")]
    purpose: Annotated[str, Field(min_length=3, max_length=160)]


class SecretRef(Contract):
    """A secret, by file name only: read through ``pel_core.secrets`` from an owner-only
    directory. Never a value, a path or a URL."""

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,62}$")]
    purpose: Annotated[str, Field(min_length=3, max_length=160)]


class SupportLabel(StrEnum):
    PROPOSED = "proposed"
    MOCK_TESTED = "mock-tested"
    DEVICE_VERIFIED = "device-verified"
    UNSUPPORTED = "unsupported"
    DEFERRED = "deferred"


class AdapterManifest(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: AppId
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    category: Literal["test", "inference", "media", "knowledge", "training", "agent", "system"]
    version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")]
    source: HttpUrl
    license: Annotated[str, Field(min_length=2, max_length=64)]
    support: SupportLabel
    platform: Platform
    runtime: Runtime
    lifecycle: Lifecycle = Lifecycle()
    health: Health
    capabilities: Annotated[tuple[CapabilityBinding, ...], Field(min_length=1, max_length=32)]
    security: Security
    resources: Resources
    data: DataHandling
    settings: Annotated[tuple[SettingRef, ...], Field(max_length=32)] = ()
    secrets: Annotated[tuple[SecretRef, ...], Field(max_length=8)] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names = [c.name for c in self.capabilities]
        if len(names) != len(set(names)):
            raise ValueError("duplicate capability")
        if self.runtime.type == "mock" and self.category != "test":
            raise ValueError("mock runtimes are for test applications only")
        if self.support is SupportLabel.DEVICE_VERIFIED and not self.resources.measured:
            raise ValueError("device-verified requires measured resources")
        return self


class CompatibilityReport(Contract):
    compatible: bool
    reasons: tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")], ...] = ()


class HealthStatus(Contract):
    healthy: bool
    detail: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")] = "ok"


class RunResult(Contract):
    model_config = Contract.model_config | {"strict": False}

    output: dict[str, Any]
    """Typed by the capability's output schema; carries no authority (blueprint 12.2)."""


def manifest_json_schema() -> dict[str, Any]:
    return AdapterManifest.model_json_schema()
