"""The workflow engine (P6.1): runs one validated template as one job.

Every node is authorized on its own:
- the owner is re-resolved from the registry before each node (revocation and expiry apply
  mid-run);
- registered gateway capabilities run through ``GatewayService.call`` (execution, read and
  release policy, release guard, ledger, receipt, audit);
- adapter-backed capabilities get a child grant issued for that node (owner and Cedar policy for
  that capability re-checked, bound to the node's own request) and verified before the handler
  runs; each is audited.
A denial is final: it stops the workflow and never triggers a fallback. A fallback runs only when a
node is unavailable or its text output cannot be traced to its inputs, and the validator ensures
the fallback sees no data its primary did not. Independent nodes run in parallel up to the
template's limit, each holding its own memory reservation. Labels propagate: a node's output takes
its capability's label or the most restrictive label of its inputs.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from pel_core.approvals import ApprovalStore, plan_digest
from pel_core.errors import PelError
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import GrantIssuer, GrantVerifier, SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job, request_digest
from pel_core.jobs.worker import Canceled, Deferred, GrantedHandler, HandlerFailed
from pel_core.resources import ResourceLedger
from pel_core.schemas import ErrorCode, TrustedContext
from pel_core.workflows.templates import (
    _INLINE,
    _WHOLE,
    LABEL_ORDER,
    OUTPUT_LABELS,
    TRANSFORMS,
    NodeSpec,
    WorkflowTemplate,
)

RUN_WORKFLOW = "run_workflow"
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
FINAL = frozenset({ErrorCode.POLICY_DENIED, ErrorCode.UNAUTHORIZED, ErrorCode.RELEASE_DENIED})
"""Outcomes that stop a workflow outright. Everything else may use a fallback."""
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
    """A node could not produce a usable result; its fallback, if any, may run."""


@dataclass
class _Run:
    job: Job
    grant: SignedGrant
    should_cancel: Callable[[], bool]
    inputs: dict[str, Any]
    outputs: dict[str, dict[str, Any]]
    labels: dict[str, str]
    lock: threading.Lock


def resolve(value: Mapping[str, Any] | None, path: str) -> Any:
    current: Any = value
    for part in path.split("."):
        many = part.endswith("[*]")
        name = part[:-3] if many else part
        if isinstance(current, list):
            current = [item.get(name) if isinstance(item, Mapping) else None for item in current]
        elif isinstance(current, Mapping):
            current = current.get(name)
        else:
            return None
        if many and not isinstance(current, list):
            return None
    return current


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "\n".join(f"- {_text(item)}" for item in value if item is not None)
    return "" if value is None else str(value)


def render(value: Any, inputs: Mapping[str, Any], outputs: Mapping[str, Mapping[str, Any]]) -> Any:
    def lookup(kind: str, name: str, path: str | None) -> Any:
        if kind == "input":
            return inputs[name]
        return resolve(outputs[name], path or "")

    if isinstance(value, str):
        whole = _WHOLE.fullmatch(value)
        if whole:
            return lookup(whole.group(1), whole.group(2), whole.group(3))
        return _INLINE.sub(lambda m: _text(lookup(m.group(1), m.group(2), m.group(3))), value)
    if isinstance(value, Mapping):
        return {key: render(item, inputs, outputs) for key, item in value.items()}
    return value


def grounded(text: str, facts: str) -> bool:
    """Every number in a model's text appears in the facts it was given."""

    def numbers(source: str) -> set[str]:
        return {m.rstrip(",").replace(",", "") for m in _NUMBER.findall(source)}

    return numbers(text) <= numbers(facts)


class WorkflowEngine:
    def __init__(
        self,
        *,
        templates: Mapping[str, WorkflowTemplate],
        service: Service,
        owners: Owners,
        issuer: GrantIssuer,
        verifier: GrantVerifier,
        handlers: Mapping[str, GrantedHandler],
        resources: ResourceLedger | None = None,
        memory_mib: Mapping[str, int] | None = None,
        lease: timedelta = timedelta(minutes=5),
        approvals: ApprovalStore | None = None,
    ) -> None:
        self._approvals = approvals
        self._templates = templates
        self._service = service
        self._owners = owners
        self._issuer = issuer
        self._verifier = verifier
        self._handlers = {k: v for k, v in handlers.items() if k not in {RUN_WORKFLOW, "ask"}}
        self._resources = resources
        self._memory = dict(memory_mib or {})
        self._lease = lease

    # --- the job handler ------------------------------------------------------------------

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        template = self._templates.get(str(job.request.get("workflow")))
        if template is None:
            raise HandlerFailed("unknown_workflow")
        inputs = self.check_inputs(template, job.request.get("inputs") or {})
        run = _Run(job, grant, should_cancel, inputs, {}, {}, threading.Lock())
        lineage: list[dict[str, Any]] = []
        fallbacks: list[str] = []
        pending = [n for n in template.nodes if n.id not in template.standby]
        done: set[str] = set()
        while pending:
            ready = [n for n in pending if set(n.depends_on) <= done][: template.max_parallel]
            if not ready:
                raise HandlerFailed("workflow_stuck")
            with ThreadPoolExecutor(max_workers=len(ready)) as pool:
                outcomes = list(pool.map(lambda n: self._attempt(template, n, run), ready))
            for node, (entries, used_fallback) in zip(ready, outcomes, strict=True):
                lineage.extend(entries)
                if used_fallback:
                    fallbacks.append(node.id)
                done.add(node.id)
                pending.remove(node)
        outputs = {
            name: resolve(run.outputs[ref.split(".")[1]], ref.split(".", 2)[2])
            for name, ref in template.outputs.items()
        }
        label = max(
            (run.labels[ref.split(".")[1]] for ref in template.outputs.values()),
            key=LABEL_ORDER.index,
            default="L0",
        )
        return {
            "workflow": template.key,
            "digest": template.digest,
            "outputs": outputs,
            "label": label,
            "lineage": lineage,
            "fallbacks_used": fallbacks,
        }

    @staticmethod
    def check_inputs(template: WorkflowTemplate, raw: Mapping[str, Any]) -> dict[str, Any]:
        if set(raw) != set(template.inputs):
            raise HandlerFailed("bad_inputs")
        inputs: dict[str, Any] = {}
        for name, spec in template.inputs.items():
            value = raw[name]
            if not isinstance(value, str):
                raise HandlerFailed("bad_inputs")
            if spec.type == "enum" and value not in spec.values:
                raise HandlerFailed("bad_inputs")
            if spec.type == "string" and not 0 < len(value) <= spec.max_length:
                raise HandlerFailed("bad_inputs")
            inputs[name] = value
        return inputs

    # --- nodes ----------------------------------------------------------------------------

    def _attempt(
        self, template: WorkflowTemplate, node: NodeSpec, run: _Run
    ) -> tuple[list[dict[str, Any]], bool]:
        try:
            return [self._node(template, node, run)], False
        except Unavailable:
            if node.fallback is None:
                raise HandlerFailed("workflow_step_failed") from None
            fallback = template.node(node.fallback)
            entry = self._node(template, fallback, run, standing_for=node.id)
            return [{"node": node.id, "capability": node.capability, "outcome": "unavailable",
                     "label": None}, entry], True  # fmt: skip

    def _owner(self, run: _Run) -> TrustedContext:
        job = run.job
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

    def _node(
        self, template: WorkflowTemplate, node: NodeSpec, run: _Run, standing_for: str | None = None
    ) -> dict[str, Any]:
        if run.should_cancel():
            raise Canceled
        ctx = self._owner(run)  # before every node: revocation and expiry apply mid-run
        if node.requires_approval:
            self._check_approval(template, run, ctx)
        with run.lock:
            arguments = render(node.arguments, run.inputs, run.outputs)
            inherited = [run.labels[d] for d in node.depends_on]
        entry: dict[str, Any] = {"node": standing_for or node.id, "capability": node.capability}
        if node.capability in TRANSFORMS:
            output: dict[str, Any] = {"result": {"text": str(arguments["text"])[:2000]}}
        elif node.capability in self._handlers:
            output = self._adapter_node(ctx, node, run, arguments)
        else:
            try:
                output = self._service.call(ctx, node.capability, arguments)
            except PelError as error:
                if error.code in FINAL:
                    raise HandlerFailed("workflow_step_denied") from None
                raise Unavailable from None
        label = OUTPUT_LABELS.get(
            node.capability, max(inherited, key=LABEL_ORDER.index, default="L0")
        )
        entry |= {"outcome": "succeeded", "label": label}
        release = output.get("release")
        if isinstance(release, Mapping) and release.get("receipt_id"):
            entry["receipt_id"] = str(release["receipt_id"])
        documents = resolve(output, "result.results[*].document_id")
        if isinstance(documents, list):
            entry["document_ids"] = sorted({str(d) for d in documents if d})
        with run.lock:
            run.outputs[standing_for or node.id] = output
            run.labels[standing_for or node.id] = label
        return entry

    def _check_approval(self, template: WorkflowTemplate, run: _Run, ctx: TrustedContext) -> None:
        """commit: the job's approval must still be approved, unexpired and bound to it."""
        approval = run.job.request.get("approval_id")
        digest = plan_digest(template.key, template.digest, run.inputs, ctx)
        if (
            self._approvals is None
            or not isinstance(approval, str)
            or not self._approvals.valid_for(approval, ctx, digest, run.job.id)
        ):
            self._service.record_step(ctx, "approval", "denied", ErrorCode.APPROVAL_REQUIRED)
            raise HandlerFailed("approval_invalid")

    def _adapter_node(
        self, ctx: TrustedContext, node: NodeSpec, run: _Run, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        parent = run.job
        child = Job(
            id=f"job-{secrets.token_hex(16)}",
            tenant_id=parent.tenant_id,
            user_id=parent.user_id,
            agent_id=parent.agent_id,
            client_id=parent.client_id,
            grant_id=parent.grant_id,
            request_digest=request_digest(node.capability, arguments),
            capability=node.capability,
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
        # A child grant for this node only: owner and this capability's policy, re-checked now.
        child_grant = self._issuer.issue(child, self._lease)
        if not self._verifier.verify(child_grant, child) or child_grant is None:
            self._service.record_step(ctx, node.capability, "denied", ErrorCode.POLICY_DENIED)
            raise HandlerFailed("not_authorized")
        reservation = self._reserve(child)
        try:
            result = dict(self._handlers[node.capability](child, run.should_cancel, child_grant))
        except HandlerFailed as failure:
            self._service.record_step(ctx, node.capability, "error", ErrorCode.BACKEND_UNHEALTHY)
            if failure.code == "not_authorized":
                raise
            raise Unavailable from None
        except Deferred:
            self._service.record_step(ctx, node.capability, "error", ErrorCode.RESOURCE_QUEUED)
            raise Unavailable from None
        finally:
            if reservation is not None and self._resources is not None:
                self._resources.release(reservation)
        if node.capability == "generate_text" and not grounded(
            str(result.get("text", "")), str(arguments.get("prompt", ""))
        ):
            self._service.record_step(ctx, node.capability, "error", ErrorCode.INTERNAL_ERROR)
            raise Unavailable
        self._service.record_step(ctx, node.capability, "allowed")
        return {"result": result}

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
