"""The policy reference monitor's interface. Callers only ever see ``PolicyDecision``."""

from __future__ import annotations

from typing import Protocol

from pel_core.schemas import PolicyDecision, ReleaseFormat, TrustedContext


class PolicyEngine(Protocol):
    """The five separate questions. Permission for one never implies another."""

    @property
    def version(self) -> str:
        """The identifier of the active policy set, recorded in every decision."""
        ...

    def allow_execution(self, ctx: TrustedContext, capability: str) -> PolicyDecision: ...

    def authorize_read(
        self, ctx: TrustedContext, capability: str, resource: str, operation: str
    ) -> PolicyDecision: ...

    def authorize_effect(self, ctx: TrustedContext, capability: str) -> PolicyDecision: ...

    def allow_release(
        self, ctx: TrustedContext, capability: str, resource: str, release_format: ReleaseFormat
    ) -> PolicyDecision: ...

    def allow_artifact_access(self, ctx: TrustedContext, artifact_id: str) -> PolicyDecision: ...
