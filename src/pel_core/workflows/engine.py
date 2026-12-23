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
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pel_core.approvals import ApprovalStore, plan_digest
from pel_core.errors import PelError
from pel_core.jobs.ask import Owners
from pel_core.jobs.grants import GrantIssuer, GrantVerifier, SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, GrantedHandler, HandlerFailed
from pel_core.resources import ResourceLedger
from pel_core.schemas import ErrorCode, TrustedContext
from pel_core.workflows.steps import Service, StepRunner, Unavailable
from pel_core.workflows.templates import (
    _INLINE,
    _WHOLE,
    LABEL_ORDER,
    OUTPUT_LABELS,
    TRANSFORMS,
    NodeSpec,
    WorkflowTemplate,
    references,
)

RUN_WORKFLOW = "run_workflow"
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
FINAL = frozenset({ErrorCode.POLICY_DENIED, ErrorCode.UNAUTHORIZED, ErrorCode.RELEASE_DENIED})
"""Outcomes that stop a workflow outright. Everything else may use a fallback."""
__all__ = ["FINAL", "RUN_WORKFLOW", "Unavailable", "WorkflowEngine", "grounded", "render"]
NOTIFY = "send_agent_notification"
"""Handled by the engine itself, not dispatched: gated, L0/L1 text, the owner's chat only."""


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
        feasible: Callable[[str], bool] | None = None,
        notify: Callable[[TrustedContext, str], int] | None = None,
        permits: Callable[[TrustedContext, str], bool | None] | None = None,
    ) -> None:
        self._approvals = approvals
        self._permits = permits
        """Cedar, by the gateway's own checks: a notify step is authorized when it sends (S2)."""
        self._feasible = feasible
        self._notify = notify
        """E5b (ADR-0027): sends text to the owner's own chat; only for gated nodes, L0/L1 only."""
        """E7: whether a model-backed capability can run now (app available, memory). When it
        cannot and the node has a fallback, the fallback runs at once instead of waiting."""
        self._templates = templates
        self._service = service
        self._handlers = {
            k: v for k, v in handlers.items() if k not in {RUN_WORKFLOW, "ask", "run_agent"}
        }
        self._steps = StepRunner(
            service=service,
            owners=owners,
            issuer=issuer,
            verifier=verifier,
            handlers=self._handlers,
            resources=resources,
            memory_mib=memory_mib,
            lease=lease,
        )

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
        skip = (
            node.fallback is not None and self._feasible is not None
            and node.capability in self._handlers and not self._feasible(node.capability)
        )  # fmt: skip
        try:
            if skip:
                raise Unavailable  # resource-aware: no point waiting for what cannot run now
            return [self._node(template, node, run)], False
        except Unavailable:
            if node.fallback is None:
                raise HandlerFailed("workflow_step_failed") from None
            fallback = template.node(node.fallback)
            try:
                entry = self._node(template, fallback, run, standing_for=node.id)
            except Unavailable:
                # A fallback that is itself unavailable ends the run like any failed step (R13);
                # before, the error escaped the handler.
                raise HandlerFailed("workflow_step_failed") from None
            outcome = "resource_fallback" if skip else "unavailable"
            return [{"node": node.id, "capability": node.capability, "outcome": outcome,
                     "label": None}, entry], True  # fmt: skip

    def _node(
        self, template: WorkflowTemplate, node: NodeSpec, run: _Run, standing_for: str | None = None
    ) -> dict[str, Any]:
        if run.should_cancel():
            raise Canceled
        ctx = self._steps.owner(run.job)  # before every node: revocation and expiry apply
        if node.requires_approval:
            self._check_approval(template, run, ctx)
        with run.lock:
            arguments = render(node.arguments, run.inputs, run.outputs)
            if node.capability in TRANSFORMS or node.capability == NOTIFY:
                # Text built here carries the labels of the nodes it quotes, not of every node it
                # waited for: a fixed "ready" message after a private step is L0 (E5b).
                quoted = {name for kind, name, _p, _w in references(node.arguments)
                          if kind == "node"}  # fmt: skip
                inherited = [run.labels[d] for d in node.depends_on if d in quoted]
            else:
                inherited = [run.labels[d] for d in node.depends_on]
        entry: dict[str, Any] = {"node": standing_for or node.id, "capability": node.capability}
        if node.capability in TRANSFORMS:
            output: dict[str, Any] = {"result": {"text": str(arguments["text"])[:2000]}}
        elif node.capability == NOTIFY:
            output = self._notify_node(ctx, node, arguments, inherited)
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

    def _notify_node(
        self, ctx: TrustedContext, node: NodeSpec, arguments: dict[str, Any], labels: list[str]
    ) -> dict[str, Any]:
        """Send to the owner's own chat (E5b, ADR-0027): the node is gated (checked above), and
        its text may carry only L0/L1 content; anything private is never put in a message."""
        label = max(labels, key=LABEL_ORDER.index, default="L0")
        if not node.requires_approval or self._notify is None:
            raise HandlerFailed("notification_unavailable")
        # An approval is not authority: the person must still be permitted to send, by the same
        # policy checks as a direct send_agent_notification call (remediation S2).
        if self._permits is None or self._permits(ctx, NOTIFY) is not True:
            self._service.record_step(ctx, NOTIFY, "denied", ErrorCode.POLICY_DENIED)
            raise HandlerFailed("workflow_step_denied")
        if LABEL_ORDER.index(label) > LABEL_ORDER.index("L1"):
            self._service.record_step(ctx, NOTIFY, "denied", ErrorCode.RELEASE_DENIED)
            raise HandlerFailed("notification_not_releasable")
        text = str(arguments.get("text", ""))[:1000]
        try:
            message = self._notify(ctx, text)  # refuses anyone but the chat's owner
        except Exception:
            self._service.record_step(ctx, NOTIFY, "error", ErrorCode.BACKEND_UNHEALTHY)
            raise Unavailable from None
        self._service.record_step(ctx, NOTIFY, "allowed")
        return {"result": {"sent": True, "message_id": message}}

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
        result = self._steps.adapter_call(
            ctx, run.job, node.capability, arguments, run.should_cancel
        )
        if node.capability == "generate_text" and not grounded(
            str(result.get("text", "")), str(arguments.get("prompt", ""))
        ):
            self._service.record_step(ctx, node.capability, "error", ErrorCode.INTERNAL_ERROR)
            raise Unavailable
        self._service.record_step(ctx, node.capability, "allowed")
        return {"result": result}
