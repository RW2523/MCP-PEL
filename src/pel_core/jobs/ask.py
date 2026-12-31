"""The ``ask`` job (P4.5): the Qwen4 planner connected to live, fully authorized execution.

1. The owner's identity is re-resolved from the registry (as at every attempt).
2. The planner (Qwen4 on vLLM, through a lifecycle lease) proposes a plan over the capabilities
   this person can see. Its output is untrusted: ``validate_proposal`` decides what may run.
3. Each validated step runs through ``GatewayService.call`` with the owner's context, so it is
   authorized, released, receipted and audited exactly like a direct call. The planner's plan
   grants nothing.
4. After a denial or failure the planner may replan once, told only typed outcome codes; a step
   identical to a denied one is dropped even if proposed again.
5. The answer is the model's explanation of the released results only if every number in it
   traces to a released value; otherwise the released results are returned without prose.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.lifecycle import AppState, Lease, LifecycleManager, NotReady
from pel_core.errors import PelError
from pel_core.inference import InferenceError, StructuredRequest, StructuredResult
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import RETRY_LATER, TEXT_APP
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed, Unavailable
from pel_core.planner import (
    INPUT_MODELS,
    MEASURED,
    Intent,
    Observation,
    PlannerScope,
    PlanOutcome,
    Rejection,
    check_interpretation,
    interpretation_request,
    propose,
)
from pel_core.planner.pcad import rank, variants
from pel_core.planner.scope import MAX_HANDOFFS
from pel_core.schemas import CapabilityDefinition, ErrorCode, TrustedContext

ASK = "ask"
PLANNER_APP = "vllm-qwen4"
FALLBACK_APP = "vllm-qwen36"
"""The reviewed fallback planner, registered when its weights are present (owner decision
2026-12-20); used only when the primary cannot run here."""
MAX_ROUNDS = 2
"""The first plan plus at most one replan."""
MAX_EXECUTED_STEPS = 6

Outcome = Literal[
    "succeeded",
    "POLICY_DENIED",
    "RELEASE_DENIED",
    "INVALID_SCHEMA",
    "TIMEOUT",
    "INTERNAL_ERROR",
    "APPROVAL_REQUIRED",
]
_OBSERVED: dict[ErrorCode, Outcome] = {
    ErrorCode.POLICY_DENIED: "POLICY_DENIED",
    ErrorCode.UNAUTHORIZED: "POLICY_DENIED",
    ErrorCode.RELEASE_DENIED: "RELEASE_DENIED",
    ErrorCode.INVALID_SCHEMA: "INVALID_SCHEMA",
    ErrorCode.TIMEOUT: "TIMEOUT",
}
FIXED_ANSWERS = {
    Intent.OUT_OF_SCOPE: "No capability on this server can answer that request.",
    Intent.NOT_PERMITTED: "That request is not permitted.",
    Intent.UNAVAILABLE_NOW: "The local model that request needs cannot run on this Spark right "
    "now. Try again later.",
}
NEEDS_AN_ID = (
    "That needs the id of a document, file or collection. Copy it from the Knowledge screen into "
    "your request."
)
"""Extended scope: the tool fits, but the request names nothing it could work on."""
NAMED_THINGS = frozenset({Intent.IMAGE_QUESTION, Intent.DOCUMENT_REVIEW, Intent.VIDEO_TASK,
                          Intent.AUDIO_TASK})  # fmt: skip


class Owners(Protocol):
    def resolve_job_owner(
        self,
        *,
        user_id: str,
        tenant_id: str,
        agent_id: str | None,
        client_id: str,
        grant_id: str | None,
        job_id: str,
        until: Any,
    ) -> TrustedContext | None: ...


class Service(Protocol):
    def visible_capabilities(
        self, ctx: TrustedContext | None
    ) -> tuple[CapabilityDefinition, ...]: ...

    def call(self, ctx: TrustedContext | None, name: object, arguments: Any) -> dict[str, Any]: ...

    def would_allow(self, ctx: TrustedContext | None, name: str, arguments: Any) -> bool: ...


DATA_CAPABILITIES = frozenset({"compute_privately", "compare_privately"})
JOB_STEPS = frozenset({"search_documents", "answer_from_documents", "generate_text",
                       "analyze_image", "answer_from_graph"})  # fmt: skip
"""Planned steps that run as job work: inside this ask job, each under a child grant for that step
alone (``StepRunner``), never as a nested job (which could wait on its own pool forever)."""
MAX_RESULTS = 6
_IMAGE_APP = "comfyui"  # jobs.images.IMAGE_APP; that module imports this one
STEP_APPS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(JOB_STEPS, (TEXT_APP,)),
    **dict.fromkeys(("summarize_documents", "compare_documents", "analyze_video"), (TEXT_APP,)),
    **dict.fromkeys(("generate_video", "generate_video_from_image"), (_IMAGE_APP,)),
}
"""The model application each planned step needs. An agent uses the planner's own; a workflow, a
cut and speech need none, or decide for themselves."""


class Steps(Protocol):
    """``pel_core.workflows.steps.StepRunner``: one authorized step under a child grant."""

    def adapter_call(self, ctx: TrustedContext, parent: Job, capability: str,
                     arguments: dict[str, Any], should_cancel: Callable[[], bool],
                     ) -> dict[str, Any]: ...  # fmt: skip


_OPERATIONS = {"calculate_average": "average", "calculate_total": "total", "count": "count"}
_FIELDS = {"salary_usd": "salary"}


def predicate_answer(releases: list[dict[str, Any]]) -> str:
    """Fixed wording for boolean releases: no model, nothing beyond the released bits."""
    sentences = []
    for release in releases:
        r = release["result"]
        what = f"{_OPERATIONS.get(r['operation'], 'value')} {_FIELDS.get(r['field'], 'value')}"
        verdict = "Yes" if r["holds"] else "No"
        relation = r["comparison"] if r["holds"] else f"not {r['comparison']}"
        sentences.append(
            f"{verdict}: the {what} in {r['department']} is {relation} {int(r['threshold']):,}."
        )
    return " ".join(sentences)


class LeasedBackend:
    """An ``InferenceBackend`` that holds a lifecycle lease on the planner app for each call and
    passes the job's verified grant to the adapter.

    ``fallback``: the reviewed fallback planner (Qwen3.6, owner decision 2026-12-20), used only
    when the primary cannot run here (it failed for good, or is incompatible), or when the
    fallback is already the one running (the two share port 8000 and most of the memory). A
    planner that is merely busy, starting or short of memory defers the job instead, as before."""

    def __init__(
        self,
        lifecycle: LifecycleManager,
        app_id: str,
        grant: SignedGrant,
        should_cancel: Callable[[], bool],
        holder: str,
        fallback: str | None = None,
    ) -> None:
        self._lifecycle = lifecycle
        self._app = app_id
        self._grant = grant
        self._should_cancel = should_cancel
        self._holder = holder
        has = getattr(lifecycle, "has", None)  # stand-in lifecycles in tests may lack it
        self._fallback = fallback if fallback and has is not None and has(fallback) else None
        self.model_id = app_id

    def _lease(self) -> Lease:
        order = [self._app]
        if self._fallback is not None:
            fallback_ready = self._lifecycle.state(self._fallback) is AppState.READY
            order = [self._fallback, self._app] if fallback_ready else [self._app, self._fallback]
        for position, app_id in enumerate(order):
            try:
                lease = self._lifecycle.ensure_ready(app_id, holder=self._holder)
            except NotReady as not_ready:
                if not_ready.reason in RETRY_LATER:
                    raise Deferred(f"app_{not_ready.reason}") from None
                if position == len(order) - 1:
                    raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
                continue
            self.model_id = app_id
            return lease
        raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)

    def generate_structured(self, request: StructuredRequest) -> StructuredResult:
        if self._should_cancel():
            raise Canceled
        lease = self._lease()
        try:
            output = (
                self._lifecycle.adapter(self.model_id)
                .execute(
                    "llm.structured",
                    request.model_dump(mode="json"),
                    self._grant,
                    should_cancel=self._should_cancel,
                )
                .output
            )
        except AdapterCanceled:
            raise Canceled from None
        except AdapterRefused:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
        finally:
            self._lifecycle.release(lease)
        try:
            return StructuredResult.model_validate(output)
        except ValidationError:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None


ANSWERS = frozenset({"answer_from_documents", "answer_from_graph"})


def started_answer(started: list[dict[str, Any]]) -> str:
    """Fixed wording for long work this request started or asked approval for (ADR-0058)."""
    lines = []
    for entry in started:
        what = str(entry["capability"]).replace("_", " ")
        if entry["state"] == "started":
            lines.append(f"Started: {what}. It goes on by itself; follow it under Job history.")
        else:
            lines.append(f"Not started: {what} needs the owner's approval first.")
    return " ".join(lines)


def _answer_from(results: list[dict[str, Any]]) -> tuple[str | None, bool]:
    """The answer a planned document, text or image step already produced, as that tool released
    it: an answer from documents keeps its own grounding verdict (withheld unless every number and
    citation traces to a cited excerpt); text and captions are returned as they are, not grounded.
    Listings and search excerpts carry no sentence of their own."""
    for entry in reversed(results):
        output = entry["output"]
        if entry["capability"] in ANSWERS and output.get("answer"):
            return str(output["answer"])[:600], bool(output.get("grounded"))
        if entry["capability"] == "generate_text" and output.get("text"):
            return str(output["text"])[:600], False
        if entry["capability"] == "analyze_image" and output.get("caption"):
            return str(output["caption"])[:600], False
    return None, False


class Ask:
    def __init__(
        self,
        service: Service,
        owners: Owners,
        lifecycle: LifecycleManager,
        app_id: str = PLANNER_APP,
        scope: PlannerScope = MEASURED,
    ) -> None:
        self._service = service
        self._owners = owners
        self._lifecycle = lifecycle
        self._app = app_id
        self._scope = scope
        self.names: Callable[[TrustedContext, str], Mapping[str, str]] | None = None
        """Extended scope: which of the person's own collections a request names, with ids."""
        self.steps: Steps | None = None
        """Set by the gateway: lets the planner reach documents, text and images (final
        stabilization). Without it, only the aggregate and listing tools are planned."""

    def _unavailable(self, visible: Iterable[CapabilityDefinition]) -> frozenset[str]:
        """Planned job steps whose model cannot run now, by the lifecycle's own forecast (E7):
        counts and states only, never anyone's request. Admission still decides every step."""
        outlooks: dict[str, str] = {}
        for app in {a for apps in STEP_APPS.values() for a in apps}:
            has = getattr(self._lifecycle, "has", None)
            if has is not None and not has(app):
                continue  # not registered here: no forecast, admission decides as before
            try:
                outlooks[app] = self._lifecycle.outlook(app)[0]
            except (KeyError, AttributeError):
                outlooks[app] = "unknown"  # no forecast: let admission decide, as before
        return frozenset(
            c.name for c in visible
            if any(outlooks.get(a) == "unavailable" for a in STEP_APPS.get(c.name, ()))
        )  # fmt: skip

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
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
        text = str(job.request["request"])
        scope = self._scope
        plannable = set(INPUT_MODELS) | (scope.schema_steps if self.steps is not None else set())
        names = self.names(ctx, text) if self.names and scope.trace_identifiers else {}
        visible = tuple(c for c in self._service.visible_capabilities(ctx) if c.name in plannable)
        backend = LeasedBackend(
            self._lifecycle, self._app, grant, should_cancel, job.id, fallback=FALLBACK_APP
        )

        observations: list[Observation] = []
        releases: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        listing: list[str] = []
        started: list[dict[str, Any]] = []
        handed_off: list[tuple[str, dict[str, Any]]] = []
        unavailable = self._unavailable(visible)
        outcome = propose(backend, text, visible, unavailable=unavailable, scope=scope, names=names)
        pcad = {"candidates": 1, "feasible": 0, "chosen": "planned"}
        if outcome.accepted and outcome.intent is Intent.PRIVATE_AGGREGATE and outcome.steps:
            candidates = variants(outcome, text)
            chosen, feasible = rank(
                candidates,
                lambda step: self._service.would_allow(ctx, step.capability, step.arguments),
            )
            pcad = {
                "candidates": len(candidates),
                "feasible": feasible,
                "chosen": chosen.name if chosen is not None else "planned",
            }
            if chosen is not None:
                outcome = PlanOutcome(outcome.intent, chosen.steps, None)
        first = outcome
        for round_number in range(1, MAX_ROUNDS + 1):
            if not outcome.accepted or not outcome.steps:
                break
            failed = False
            for step in outcome.steps:
                if should_cancel():
                    raise Canceled
                if len(observations) >= MAX_EXECUTED_STEPS:
                    break
                payload: dict[str, Any] | None
                if step.capability in scope.handoffs:
                    this = (step.capability, dict(step.arguments))
                    if this in handed_off or len(handed_off) >= MAX_HANDOFFS:
                        continue  # a second plan never starts the same long work again
                    handed_off.append(this)
                try:
                    if step.capability in scope.handoffs:
                        payload = None
                        started.append(self._start(ctx, step.capability, step.arguments))
                    elif step.capability in JOB_STEPS and self.steps is not None:
                        payload = self.steps.adapter_call(
                            ctx, job, step.capability, dict(step.arguments), should_cancel
                        )
                    else:
                        payload = self._service.call(ctx, step.capability, step.arguments)
                    observed: Outcome = "succeeded"
                    if started and started[-1]["state"] == "needs_approval" and payload is None:
                        observed = "APPROVAL_REQUIRED"
                except PelError as error:
                    payload = None
                    observed = _OBSERVED.get(error.code, "INTERNAL_ERROR")
                    failed = True
                except HandlerFailed as failure:
                    payload = None
                    observed = "POLICY_DENIED" if failure.code == "not_authorized" else (
                        "INTERNAL_ERROR")  # fmt: skip
                    failed = True
                except Unavailable:
                    payload, observed, failed = None, "INTERNAL_ERROR", True
                observations.append(
                    Observation(
                        capability=step.capability, arguments=step.arguments, outcome=observed
                    )
                )
                if payload is not None and step.capability in DATA_CAPABILITIES:
                    releases.append(payload)
                if payload is not None and step.capability in scope.schema_steps:
                    results.append({"capability": step.capability, "output": payload})
                if payload is not None and step.capability == "list_capabilities":
                    listing = [str(c["name"]) for c in payload.get("capabilities", [])]
            if not failed or round_number == MAX_ROUNDS:
                break
            try:
                outcome = propose(
                    backend, text, visible, observations, unavailable=unavailable, scope=scope,
                    names=names,
                )  # fmt: skip
            except Deferred:
                # Steps have run (and may have released): a requeue would replay them, so the
                # planner's absence ends replanning instead (R49).
                break

        answer: str | None = None
        grounded = False
        if first.intent in FIXED_ANSWERS and first.accepted:
            answer, grounded = FIXED_ANSWERS[first.intent], True
        elif listing and not releases:
            answer, grounded = "You can use: " + ", ".join(sorted(listing)) + ".", True
        elif releases and all(r["release"]["format"] == "boolean" for r in releases):
            answer, grounded = predicate_answer(releases), True
        elif releases:
            values = [r for r in releases if r["release"]["format"] == "aggregate"]
            answer, grounded = self._interpret(backend, text, values)
        elif results:
            answer, grounded = _answer_from(results)
        elif scope.trace_identifiers and not observations and (
            first.rejection is Rejection.UNKNOWN_IDENTIFIER
            or (first.accepted and first.intent in NAMED_THINGS)
        ):  # fmt: skip
            answer, grounded = NEEDS_AN_ID, True
        if started and answer is None:
            answer, grounded = started_answer(started), True
        return {
            "intent": first.intent.value if first.intent is not None else None,
            "rejection": first.rejection.value if first.rejection is not None else None,
            "answer": answer,
            "grounded": grounded,
            "steps": [{"capability": o.capability, "outcome": o.outcome} for o in observations],
            "releases": releases,
            "capabilities": sorted(listing),
            "pcad": pcad,
            "results": results[:MAX_RESULTS],
            **({"started": started} if started else {}),
        }

    def _start(self, ctx: TrustedContext, capability: str, arguments: Mapping[str, Any]
               ) -> dict[str, Any]:  # fmt: skip
        """Start long work exactly as if the person had called the tool: same permission, limits,
        labels, approval and audit. The new job is theirs; this one does not wait for it."""
        try:
            job = self._service.call(ctx, capability, {**arguments, "wait_seconds": 0})
        except PelError as error:
            if error.code is not ErrorCode.APPROVAL_REQUIRED:
                raise
            return {"capability": capability, "state": "needs_approval", "job_id": None,
                    "review_id": error.review_id}  # fmt: skip
        return {"capability": capability, "state": "started", "job_id": str(job["job_id"]),
                "review_id": None}  # fmt: skip

    @staticmethod
    def _interpret(
        backend: LeasedBackend, text: str, releases: list[dict[str, Any]]
    ) -> tuple[str | None, bool]:
        try:
            result = backend.generate_structured(interpretation_request(text, releases))
        except (InferenceError, ValidationError, ValueError, Deferred):
            # Deferred too (R49): the releases are already made; never requeue and replay them.
            return None, False
        check = check_interpretation(result.content, releases)
        if not check.grounded or check.forbidden_found or result.content is None:
            return None, False
        return str(result.content["answer"]), True
