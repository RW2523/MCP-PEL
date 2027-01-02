"""Model, document and image steps run in a confined process each (final stabilization,
ADR-0029).

``IsolatedAdapter`` wraps one of MCP-PEL's reviewed adapters. The control plane stays in the
gateway, which is the one controller of the applications: ``manifest``, ``check_compatibility``,
``start``, ``health`` and ``stop`` are the wrapped adapter's own. ``execute``, the only place a job
talks to a model server, runs in ``pel_core.sandbox.adapter_executor`` instead:

- its own systemd user scope: memory, CPU and process caps for the whole step;
- Landlock: read the runtime and MCP-PEL's code, write a fresh work directory, connect over TCP
  to the application's one port and nothing else; seccomp: TCP stream sockets only;
- no database credential, token or key; it checks the signed grant itself;
- cancellation and revocation kill its process group (the worker's ``should_cancel``);
- its answer is one bounded JSON object, which the handler then validates as before.

Refusals keep their codes (``AdapterRefused``), so handlers, tests and audit see the same
outcomes in both cases.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from pel_core.adapters import live
from pel_core.adapters.base import AdapterCanceled, AdapterRefused, ApplicationAdapter
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.clock import utc_now
from pel_core.incidents import SecurityIncident
from pel_core.jobs.grants import GrantVerifier, SignedGrant
from pel_core.jobs.worker import current_grant
from pel_core.sandbox.adapter_executor import APPS
from pel_core.sandbox.runner import (
    SandboxFailed,
    grant_document,
    public_key_pem,
    run_confined,
)
from pel_core.sandbox.scope import user_scopes_available


@dataclass(frozen=True)
class StepLimits:
    """Hard limits for one adapter step (enforced by the kernel: cgroup and rlimits)."""

    memory_mib: int = 1536
    cpu_seconds: int = 600
    cpu_quota_percent: int = 200
    """At most two cores' worth of CPU time per second (the model server does the heavy work)."""
    max_tasks: int = 64
    timeout_seconds: float = 900.0
    max_output_bytes: int = 32 * 1024 * 1024


CANCEL_GRACE_SECONDS = 10.0
"""How long a cancelled step may take to undo its own work (its prompt) before it is killed."""

STEP_LIMITS: dict[str, StepLimits] = {
    "ollama": StepLimits(),
    "vllm-qwen4": StepLimits(timeout_seconds=600.0),
    "vllm-qwen36": StepLimits(timeout_seconds=600.0),
    "trtllm-qwen3-8b": StepLimits(timeout_seconds=600.0),
    "comfyui": StepLimits(timeout_seconds=1900.0),  # W3: a video takes minutes (ADR-0038)
}


class IsolatedAdapter:
    def __init__(
        self,
        inner: ApplicationAdapter,
        app: str,
        public_key: Callable[[], Ed25519PublicKey | None],
        work_root: Path,
        limits: StepLimits | None = None,
        cgroup: bool | None = None,
        require_limits: bool = True,
    ) -> None:
        if app not in APPS:
            raise ValueError(f"no confined step is reviewed for {app}")
        self._inner = inner
        self._app = app
        self._public_key = public_key
        self._work_root = work_root
        self._limits = limits or STEP_LIMITS.get(app, StepLimits())
        self._cgroup = user_scopes_available() if cgroup is None else cgroup
        self._require_limits = require_limits
        """The step's memory, CPU and process caps for its whole tree need a systemd user scope;
        without one the step refuses to run rather than run uncapped (remediation R4). Only tests
        on a machine without user scopes (a CI runner) set this to False."""
        work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        work_root.chmod(0o700)

    @property
    def inner(self) -> ApplicationAdapter:
        return self._inner

    @property
    def limits(self) -> StepLimits:
        return self._limits

    # --- control plane: the gateway's own -------------------------------------------------------

    def manifest(self) -> AdapterManifest:
        return self._inner.manifest()

    def check_compatibility(self) -> CompatibilityReport:
        return self._inner.check_compatibility()

    def start(self) -> None:
        self._inner.start()

    def health(self) -> HealthStatus:
        return self._inner.health()

    def stop(self) -> None:
        self._inner.stop()

    def __getattr__(self, name: str) -> Any:
        # Read-only helpers of the wrapped adapter (``has_vision``, ``verified_models``) stay
        # available; ``execute`` is defined below and never reaches the wrapped one.
        if name == "execute":
            raise AttributeError(name)
        return getattr(self._inner, name)

    # --- the data plane: one confined process per step ------------------------------------------

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        if grant is None:
            raise AdapterRefused("no_grant")
        if self._require_limits and not self._cgroup:
            raise AdapterRefused("isolation_unavailable")  # never run without its caps (R4)
        # The step checks the grant's time window itself, so it gets the job's latest
        # re-authorized grant, not the first one (which lives only as long as the job's lease).
        grant = current_grant(grant)
        key = self._public_key()
        if key is None:
            raise AdapterRefused("no_grant")
        # The gateway checks first. A grant it already sees as expired or not for this
        # application (a revoked job winding down) is an ordinary refusal; only a grant the
        # gateway accepts and the confined step rejects is a sign of tampering (an incident).
        body = GrantVerifier({grant.key_id: key}, utc_now).signed_body(grant)
        if body is None or body.get("capability") not in APPS[self._app][1]:
            raise AdapterRefused("not_authorized")
        message: dict[str, Any] = {
            "operation": operation,
            "parameters": dict(parameters),
            "grant": grant_document(grant),
            "public_key": public_key_pem(key),
        }
        on_piece = live.listener()  # someone may watch this answer being written (ADR-0063)
        if on_piece is not None:
            message["live"] = True
        limits = self._limits
        try:
            output = run_confined(
                ["pel_core.sandbox.adapter_executor", "--app", self._app],
                message, work_root=self._work_root, memory_mib=limits.memory_mib,
                cpu_seconds=limits.cpu_seconds, max_tasks=limits.max_tasks, cgroup=self._cgroup,
                timeout_seconds=limits.timeout_seconds, should_cancel=should_cancel,
                max_output=limits.max_output_bytes, cpu_quota_percent=limits.cpu_quota_percent,
                cancel_grace_seconds=CANCEL_GRACE_SECONDS, on_piece=on_piece,
            )  # fmt: skip
        except SandboxFailed as failed:
            if failed.code == "canceled":
                raise AdapterCanceled from None
            if failed.code == "not_authorized":
                raise SecurityIncident("forged_or_expired_grant", "step_rejected_grant") from None
            if failed.code == "confinement_failed":
                raise SecurityIncident("confinement_failed", "step_not_confined") from None
            if failed.code.startswith("refused:"):
                raise AdapterRefused(failed.code.removeprefix("refused:")) from None
            raise AdapterRefused(f"step_{failed.code}"[:64]) from None
        return RunResult(output=output)
