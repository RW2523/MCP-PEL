"""The adapter interface (blueprint 12.2). Installation is never part of it: provisioning is a
separate, privileged, operator-approved step."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.jobs.grants import SignedGrant


class AdapterRefused(Exception):
    """The adapter will not do this (unknown operation, missing grant, not running)."""


class AdapterCanceled(Exception):
    """The caller's cancellation was seen and the backend call was abandoned."""


class ApplicationAdapter(Protocol):
    def manifest(self) -> AdapterManifest: ...

    def check_compatibility(self) -> CompatibilityReport: ...

    def start(self) -> None:
        """Start the application with its reviewed profile. Idempotent; may be slow."""
        ...

    def health(self) -> HealthStatus: ...

    def stop(self) -> None:
        """Stop the instance this adapter started. Idempotent. Never touches other services."""
        ...

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = ...,
    ) -> RunResult:
        """Run one operation. Refuses without a grant; the worker has already verified it.
        Long operations check ``should_cancel`` and raise AdapterCanceled when it is true."""
        ...
