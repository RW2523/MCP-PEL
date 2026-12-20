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
