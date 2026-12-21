"""One authorized step inside a running job: shared by the workflow engine and agent workers.

A step never inherits authority from the job that runs it:
- the owner is re-resolved from the registry before each step (revocation and expiry apply
  mid-run);
- a registered gateway capability runs through ``GatewayService.call`` (execution, read and
  release policy, release guard, ledger, receipt, audit);
- an adapter-backed capability gets a child grant issued for that step alone (owner and Cedar
  policy for that capability re-checked, bound to the step's own request), verified before the
  handler runs, under its own memory reservation; each is audited.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Mapping
from datetime import timedelta
from typing import Any, Protocol

from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import GrantIssuer, GrantVerifier
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job, request_digest
from pel_core.jobs.worker import Deferred, GrantedHandler, HandlerFailed
from pel_core.resources import ResourceLedger
from pel_core.schemas import ErrorCode, TrustedContext

RESERVATION_WAIT_SECONDS = 60.0


class Service(Protocol):
    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]: ...

    def record_step(
        self,
        ctx: TrustedContext | None,
        capability: str,
        outcome: str,
        error_code: ErrorCode | None = None,
    ) -> None: ...


class Unavailable(Exception):
    """A step could not produce a usable result (not a denial)."""


class StepRunner:
    def __init__(
        self,
        *,
        service: Service,
        owners: Owners,
        issuer: GrantIssuer,
        verifier: GrantVerifier,
        handlers: Mapping[str, GrantedHandler],
        resources: ResourceLedger | None = None,
        memory_mib: Mapping[str, int] | None = None,
        lease: timedelta = timedelta(minutes=5),
    ) -> None:
        self.service = service
        self.handlers = handlers
        self._owners = owners
        self._issuer = issuer
        self._verifier = verifier
        self._resources = resources
        self._memory = dict(memory_mib or {})
        self._lease = lease

    def owner(self, job: Job) -> TrustedContext:
        """The job's owner as the registry knows them now, or ``not_authorized``."""
        ctx = self._owners.resolve_job_owner(
            user_id=job.user_id,
            tenant_id=job.tenant_id,
            agent_id=job.agent_id,
            client_id=job.client_id,
            grant_id=job.grant_id,
            job_id=job.id,
            until=job.deadline,
        )
        if ctx is None:
            raise HandlerFailed("not_authorized")
        return ctx

    def adapter_call(
        self,
        ctx: TrustedContext,
        parent: Job,
        capability: str,
        arguments: dict[str, Any],
        should_cancel: Callable[[], bool],
    ) -> dict[str, Any]:
        """Run an adapter-backed capability under a child grant for this step alone."""
        child = Job(
            id=f"job-{secrets.token_hex(16)}",
            tenant_id=parent.tenant_id,
            user_id=parent.user_id,
            agent_id=parent.agent_id,
            client_id=parent.client_id,
            grant_id=parent.grant_id,
            request_digest=request_digest(capability, arguments),
            capability=capability,
            side_effect="none",
            state=JobState.RUNNING,
            attempts=1,
            max_attempts=1,
            lease_owner=parent.lease_owner,
            lease_expires_at=parent.lease_expires_at,
            not_before=parent.not_before,
            deadline=parent.deadline,
            request=arguments,
            result=None,
            error_code=None,
        )
        # A child grant for this step only: owner and this capability's policy, re-checked now.
        child_grant = self._issuer.issue(child, self._lease)
        if not self._verifier.verify(child_grant, child) or child_grant is None:
            self.service.record_step(ctx, capability, "denied", ErrorCode.POLICY_DENIED)
            raise HandlerFailed("not_authorized")
        reservation = self._reserve(child)
        try:
            return dict(self.handlers[capability](child, should_cancel, child_grant))
        except HandlerFailed as failure:
            self.service.record_step(ctx, capability, "error", ErrorCode.BACKEND_UNHEALTHY)
            if failure.code == "not_authorized":
                raise
            raise Unavailable from None
        except Deferred:
            self.service.record_step(ctx, capability, "error", ErrorCode.RESOURCE_QUEUED)
            raise Unavailable from None
        finally:
            if reservation is not None and self._resources is not None:
                self._resources.release(reservation)

    def _reserve(self, child: Job) -> Any:
        if self._resources is None:
            return None
        need = self._memory.get(child.capability, 64)
        deadline = time.monotonic() + RESERVATION_WAIT_SECONDS
        while True:
            reservation = self._resources.reserve("job", child.id, need, self._lease * 2)
            if reservation is not None:
                return reservation
            if time.monotonic() > deadline:
                raise Unavailable
            time.sleep(0.5)
