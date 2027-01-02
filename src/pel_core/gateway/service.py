"""The gateway's control loop, independent of any transport.

Every request follows the same order, and the order is the security design:

1. the identity must be resolved and inside its time window;
2. the capability must be registered and the caller permitted to run it - a
   hidden capability and a non-existent one are indistinguishable;
3. only then are the arguments parsed;
4. the read and the release are each authorized before anything runs;
5. the private computation runs with the server-resolved tenant;
6. the release guard re-checks the decision and the output contract;
7. the committer re-checks the grant, applies the disclosure ledger, signs a receipt and writes
   the audit record, all in one transaction; only then is the result returned.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import JsonValue

from pel_core.adapters.live import LiveTexts
from pel_core.audit.log import AuditEvent, AuditSink, identity_fields, new_event_id
from pel_core.clock import Clock
from pel_core.emergency import ALLOWED_DURING_STOP
from pel_core.errors import PelError
from pel_core.gateway.agent_tools import AgentTools
from pel_core.gateway.artifact_tools import ArtifactTools
from pel_core.gateway.document_tools import DocumentTools
from pel_core.gateway.forecast_tools import ForecastTools
from pel_core.gateway.job_tools import JobTools
from pel_core.gateway.preview_tools import PreviewTools
from pel_core.gateway.schedule_tools import ScheduleTools
from pel_core.gateway.self_service_tools import SelfServiceTools
from pel_core.gateway.vision_tools import VisionTools
from pel_core.gateway.workflow_tools import WorkflowTools
from pel_core.guard import ReleaseGuard, parse_arguments
from pel_core.incidents import Incidents
from pel_core.ledger import Disclosure, ReleaseCommitter
from pel_core.policy import PolicyEngine
from pel_core.presentations import PresentationTools
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import COMPARE_PRIVATELY, COMPUTE_PRIVATELY, LIST_CAPABILITIES
from pel_core.runtime.aggregate import AggregateRequest, CompareRequest, FinanceStore
from pel_core.schemas import (
    CapabilityDefinition,
    Contract,
    ErrorCode,
    PolicyDecision,
    ReasonCode,
    ReleaseFormat,
    SideEffectClass,
    TrustedContext,
)
from pel_core.scopes import within_client_scopes
from pel_core.web.body import has_nul

_logger = logging.getLogger("pel.gateway")

Payload = dict[str, JsonValue]
Arguments = Mapping[str, object] | None


class _NoArguments(Contract):
    """The input model of a capability that takes no arguments."""


@dataclass
class _Trace:
    """What the audit log will say about one request. Metadata only."""

    capability: str | None = None
    policy_id: str | None = None
    release_format: ReleaseFormat | None = None
    decision_ids: list[str] = field(default_factory=list)
    audited: bool = False
    """True once the release transaction has written this request's audit record."""

    def note(self, decision: PolicyDecision) -> PolicyDecision:
        self.decision_ids.append(decision.decision_id)
        if decision.allowed:
            self.policy_id = decision.policy_id
        return decision


def _job_handler(
    method: Callable[[TrustedContext, Arguments], Payload],
) -> Callable[[TrustedContext, Arguments, _Trace], Payload]:
    def handle(ctx: TrustedContext, arguments: Arguments, trace: _Trace) -> Payload:
        return method(ctx, arguments)

    return handle


EXTERNAL_EFFECTS = frozenset({"send_agent_notification"})
"""The only external effects, each behind the egress gateway and an approval (ADR-0027)."""


class GatewayService:
    def __init__(
        self,
        *,
        registry: CapabilityRegistry,
        policy: PolicyEngine,
        store: FinanceStore,
        release_guard: ReleaseGuard,
        committer: ReleaseCommitter,
        audit: AuditSink,
        clock: Clock,
        policy_hash: str,
        job_tools: JobTools | None = None,
        artifact_tools: ArtifactTools | None = None,
        document_tools: DocumentTools | None = None,
        workflow_tools: WorkflowTools | None = None,
        agent_tools: AgentTools | None = None,
        vision_tools: VisionTools | None = None,
        schedule_tools: ScheduleTools | None = None,
        presentation_tools: PresentationTools | None = None,
        forecast_tools: ForecastTools | None = None,
        self_service: SelfServiceTools | None = None,
        preview_tools: PreviewTools | None = None,
        extra_tools: Mapping[str, Callable[[TrustedContext, Any], Payload]] | None = None,
        incidents: Incidents | None = None,
        emergency_stop: Callable[[], bool] | None = None,
        tool_scopes: Mapping[str, str] | None = None,
        live_texts: LiveTexts | None = None,
    ) -> None:
        self._live_texts = live_texts
        self._job_tools = job_tools
        self._tool_scopes: Mapping[str, str] = tool_scopes or {}
        """Tool → its catalog group's scope name, for applications' ceilings (ADR-0045)."""
        self._incidents = incidents
        self._emergency_stop = emergency_stop
        self._registry = registry
        self._output_checks: dict[str, Draft202012Validator] = {}
        self._policy = policy
        self._store = store
        self._committer = committer
        self._policy_hash = policy_hash
        self._release_guard = release_guard
        self._audit = audit
        self._clock = clock
        self._handlers: dict[str, Callable[[TrustedContext, Arguments, _Trace], Payload]] = {
            LIST_CAPABILITIES.name: self._list_capabilities,
            COMPUTE_PRIVATELY.name: self._compute_privately,
            COMPARE_PRIVATELY.name: self._compare_privately,
        }
        if workflow_tools is not None:
            workflow_tools.bind_permits(self.permits)  # validation asks the same checks (F1)
            for name in ("run_workflow", "list_workflows", "validate_workflow"):
                self._handlers[name] = _job_handler(getattr(workflow_tools, name))
        if agent_tools is not None:
            for name in ("run_agent", "list_agents", "apply_code_change"):
                self._handlers[name] = _job_handler(getattr(agent_tools, name))
        for name, tool in (extra_tools or {}).items():  # E5b and later: one handler each
            self._handlers[name] = _job_handler(tool)
        if forecast_tools is not None:
            self._handlers["estimate_job_resources"] = _job_handler(
                forecast_tools.estimate_job_resources
            )
        if self_service is not None:  # F1 (ADR-0033): answers about the caller only
            self_service.bind(self._permitted)
            for name in (
                "get_my_permissions",
                "get_disclosure_status",
                "verify_receipt",
                "list_models",
                "get_model_status",
                "get_system_status",
                "list_my_jobs",  # W4 (ADR-0039)
                "list_my_approvals",
            ):
                self._handlers[name] = _job_handler(getattr(self_service, name))
        if preview_tools is not None:  # F1: the same checks as a call, and nothing runs
            preview_tools.bind(self._registry.get, self.permits)
            self._handlers["preview_execution"] = _job_handler(preview_tools.preview_execution)
        if presentation_tools is not None:
            self._handlers["extract_presentation"] = _job_handler(
                presentation_tools.extract_presentation
            )
        if schedule_tools is not None:
            for name in ("schedule_task", "list_schedules", "cancel_schedule"):
                self._handlers[name] = _job_handler(getattr(schedule_tools, name))
        if vision_tools is not None:
            for name in (
                "start_vision_session",
                "get_vision_observations",
                "update_vision_session",
                "stop_vision_session",
            ):
                self._handlers[name] = _job_handler(getattr(vision_tools, name))
        if document_tools is not None:
            for name in (
                "index_document",
                "search_documents",
                "answer_from_documents",
                "list_documents",
                "delete_document",
                "build_knowledge_graph",  # W3 (ADR-0037)
                "query_knowledge_graph",
                "answer_from_graph",
                "export_knowledge_graph",  # ADR-0046
                "delete_knowledge_graph",
                "create_collection",  # ADR-0054
                "update_collection",
                "list_collections",
                "delete_collection",
                "summarize_documents",  # ADR-0056
                "compare_documents",
            ):
                self._handlers[name] = _job_handler(getattr(document_tools, name))
        if artifact_tools is not None:
            for name in ("store_artifact", "list_artifacts", "delete_artifact"):
                self._handlers[name] = _job_handler(getattr(artifact_tools, name))
        if job_tools is not None:
            job_tools.bind_permits(self.permits)  # stored results are re-authorized (S1)
            for name in (
                "submit_mock_task",
                "generate_text",
                "generate_structured_output",  # ADR-0047
                "ask",
                "analyze_image",
                "generate_image",
                "generate_video",  # W3 (ADR-0038)
                "generate_video_from_image",
                "list_video_workflows",
                "analyze_document",
                "generate_embeddings",
                "get_job_status",
                "cancel_job",
                "get_job_result",
            ):
                self._handlers[name] = _job_handler(getattr(job_tools, name))

    # --- discovery ---------------------------------------------------------

    def all_capabilities(self) -> tuple[CapabilityDefinition, ...]:
        """Every registered capability (for typed tool descriptions; grants nothing)."""
        return tuple(self._registry.all())

    def visible_capabilities(self, ctx: TrustedContext | None) -> tuple[CapabilityDefinition, ...]:
        """The capabilities this caller may see. Never raises; when in doubt, returns nothing."""
        try:
            visible = self._permitted(ctx)
            self._record("discover", "allowed" if visible else "denied", ctx, _Trace(), None)
        except Exception as error:
            _logger.error("discovery failed: %s", type(error).__name__)
            return ()
        return visible

    def _permitted(self, ctx: TrustedContext | None) -> tuple[CapabilityDefinition, ...]:
        if ctx is None or not ctx.is_active(self._clock()):
            return ()
        return tuple(
            definition
            for definition in self._registry.all()
            if within_client_scopes(ctx, definition, self._tool_scopes)
            and self._policy.allow_execution(ctx, definition.name).allowed
            and (
                definition.side_effect is SideEffectClass.NONE
                or self._policy.authorize_effect(ctx, definition.name).allowed
            )
        )

    def permits(self, ctx: TrustedContext, name: str) -> bool | None:
        """Whether ``ctx`` may use the tool ``name`` now, by the same checks as a call (None when
        it is not a gateway tool). Used to re-authorize a stored result before it is released
        and a workflow's notification at the moment it is sent."""
        definition = self._registry.get(name)
        if definition is None:
            return None
        if not within_client_scopes(ctx, definition, self._tool_scopes):
            return False
        if not self._policy.allow_execution(ctx, definition.name).allowed:
            return False
        return (
            definition.side_effect is SideEffectClass.NONE
            or self._policy.authorize_effect(ctx, definition.name).allowed
        )

    def live_text(self, ctx: TrustedContext, job_id: str) -> str | None:
        """The caller's own ``generate_text`` answer as far as it is written (ADR-0063), or None.
        Not an MCP tool: only the workspace's chat asks. Each reading is authorized like
        ``get_job_result``; the first one of each text is audited before anything leaves, and so
        is every refusal.

        Raises:
            PelError: when the caller may not read it (any more).
        """
        if self._live_texts is None or self._job_tools is None:
            return None
        trace = _Trace(capability="get_job_result")
        try:
            if not ctx.is_active(self._clock()):
                raise PelError(ErrorCode.UNAUTHORIZED, ReasonCode.CONTEXT_INACTIVE)
            if self._emergency_stop is not None and self._emergency_stop():
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.EMERGENCY_STOP)
            if self.permits(ctx, "get_job_result") is not True:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
            return self._job_tools.unfinished_text(
                ctx, job_id, self._live_texts,
                lambda: self._record("call", "allowed", ctx, trace, None),
            )  # fmt: skip
        except PelError as error:
            self._record_quietly("call", "denied", ctx, trace, error)
            raise
        except Exception as error:
            _logger.error("live text failed: %s", type(error).__name__)
            raise PelError(ErrorCode.INTERNAL_ERROR, ReasonCode.INTERNAL_FAILURE) from None

    # --- calls -------------------------------------------------------------

    def call(self, ctx: TrustedContext | None, name: object, arguments: Arguments) -> Payload:
        """Run one capability and return its approved payload.

        Raises:
            PelError: for every outcome other than an approved release.
        """
        trace = _Trace()
        try:
            payload = self._dispatch(ctx, name, arguments, trace)
            # The audit record is part of the release: if it cannot be written, nothing leaves.
            if not trace.audited:
                self._record("call", "allowed", ctx, trace, None)
        except PelError as error:
            self._record_quietly("call", "denied", ctx, trace, error)
            raise
        except Exception as error:
            _logger.error("request failed: %s", type(error).__name__)
            internal = PelError(ErrorCode.INTERNAL_ERROR, ReasonCode.INTERNAL_FAILURE)
            self._record_quietly("call", "error", ctx, trace, internal)
            raise internal from None
        return payload

    def _dispatch(
        self, ctx: TrustedContext | None, name: object, arguments: Arguments, trace: _Trace
    ) -> Payload:
        if ctx is None:
            raise PelError(ErrorCode.UNAUTHORIZED, ReasonCode.IDENTITY_UNRESOLVED)
        if not ctx.is_active(self._clock()):
            raise PelError(ErrorCode.UNAUTHORIZED, ReasonCode.CONTEXT_INACTIVE)

        definition = self._registry.get(name) if isinstance(name, str) else None
        if definition is None:
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.UNREGISTERED_CAPABILITY)
        trace.capability = definition.name
        if (
            self._emergency_stop is not None
            and definition.name not in ALLOWED_DURING_STOP
            and self._emergency_stop()
        ):  # the owner's emergency stop (F1): only a few read-only answers about the caller
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.EMERGENCY_STOP)
        if not within_client_scopes(ctx, definition, self._tool_scopes):
            # an application only within the scopes the owner allowed it (ADR-0045)
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.OUTSIDE_CLIENT_SCOPE)

        execution = trace.note(self._policy.allow_execution(ctx, definition.name))
        if not execution.allowed:
            raise PelError(ErrorCode.POLICY_DENIED, execution.reason)
        if definition.side_effect is not SideEffectClass.NONE:
            # Writes are authorized on their own, apart from execution (R05). External effects
            # exist only for the reviewed few that go through the egress gateway and an
            # approval (E5b, ADR-0027); any other effect class is refused outright.
            allowed_external = (
                definition.side_effect is SideEffectClass.EXTERNAL_EFFECT
                and definition.name in EXTERNAL_EFFECTS
            )
            if definition.side_effect is not SideEffectClass.PRIVATE_WRITE and not allowed_external:
                raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.EXPLICIT_DENY)
            effect = trace.note(self._policy.authorize_effect(ctx, definition.name))
            if not effect.allowed:
                raise PelError(ErrorCode.POLICY_DENIED, effect.reason)

        handler = self._handlers.get(definition.name)
        if handler is None:
            raise PelError(ErrorCode.NOT_INSTALLED, ReasonCode.UNREGISTERED_CAPABILITY)
        if has_nul(arguments):  # never storable in PostgreSQL: invalid, for every channel (W6)
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        payload = handler(ctx, arguments, trace)
        self._check_output(definition, payload, ctx)
        return payload

    def _precheck_release(self, capability: str, envelope: Any) -> None:
        """Check a release against its tool's output schema before it is committed, with a
        well-formed stand-in for the receipt id the commit will assign."""
        definition = self._registry.get(capability)
        if definition is None:
            raise PelError(ErrorCode.INTERNAL_ERROR, ReasonCode.INTERNAL_FAILURE)
        provisional = envelope.model_dump(mode="json")
        provisional["release"]["receipt_id"] = "rcpt-" + "0" * 32
        self._check_output(definition, provisional)

    def _check_output(
        self, definition: CapabilityDefinition, payload: Payload, ctx: TrustedContext | None = None
    ) -> None:
        """Egress gate: nothing leaves unless it matches the capability's declared output schema
        (closed objects, enums, string lengths, list sizes). A mismatch is a defect on our side,
        so the result is withheld and the call fails closed (stabilization R06)."""
        checker = self._output_checks.get(definition.name)
        if checker is None:
            checker = Draft202012Validator(dict(definition.output_schema))
            self._output_checks[definition.name] = checker
        if not checker.is_valid(payload):
            _logger.error("output schema violation: %s", definition.name)
            if self._incidents is not None:  # severe: alert, and quarantine the job it came from
                job_id = payload.get("job_id")
                self._incidents.record(
                    "output_schema_violation", "schema_mismatch", capability=definition.name,
                    job_id=job_id if isinstance(job_id, str) else None,
                    tenant_id=ctx.tenant_id if ctx is not None else None,
                )  # fmt: skip
            raise PelError(ErrorCode.INTERNAL_ERROR, ReasonCode.INTERNAL_FAILURE)

    # --- capability handlers -----------------------------------------------

    def _list_capabilities(
        self, ctx: TrustedContext, arguments: Arguments, trace: _Trace
    ) -> Payload:
        parse_arguments(_NoArguments, arguments)
        return {
            "capabilities": [
                {
                    "name": definition.name,
                    "version": definition.version,
                    "description": definition.description,
                }
                for definition in self._permitted(ctx)
            ]
        }

    def _compute_privately(
        self, ctx: TrustedContext, arguments: Arguments, trace: _Trace
    ) -> Payload:
        capability = COMPUTE_PRIVATELY.name
        request = parse_arguments(AggregateRequest, arguments)

        read = trace.note(
            self._policy.authorize_read(ctx, capability, request.resource, request.operation)
        )
        if not read.allowed:
            raise PelError(ErrorCode.POLICY_DENIED, read.reason)

        # Authorize the release before running anything: no computation for an output
        # that could never be released.
        release = trace.note(
            self._policy.allow_release(ctx, capability, request.resource, ReleaseFormat.AGGREGATE)
        )
        if not release.allowed:
            raise PelError(ErrorCode.RELEASE_DENIED, release.reason)

        computation = self._store.aggregate(
            tenant_id=ctx.tenant_id,
            field=request.parameters.field,
            department=request.parameters.department,
        )
        envelope = self._release_guard.release_aggregate(
            request=request, computation=computation, decision=release
        )
        trace.release_format = envelope.release.format
        disclosure = Disclosure(
            ctx=ctx,
            capability=capability,
            capability_version=COMPUTE_PRIVATELY.version,
            adapter_id=self._store.adapter_id,
            resource=request.resource,
            operation=request.operation,
            field=request.parameters.field,
            members=computation.members,
            decision=release,
            decision_ids=tuple(trace.decision_ids),
            policy_hash=self._policy_hash,
        )
        # The output check runs before the release is recorded (R39): a result that could never
        # leave must not spend budget, get a receipt or be audited as released.
        self._precheck_release(capability, envelope)
        released = self._committer.commit(
            disclosure,
            envelope,
            lambda receipt_id: self._event("call", "allowed", ctx, trace, None, receipt_id),
        )
        trace.audited = True
        return released.model_dump(mode="json")

    def _compare_privately(
        self, ctx: TrustedContext, arguments: Arguments, trace: _Trace
    ) -> Payload:
        capability = COMPARE_PRIVATELY.name
        request = parse_arguments(CompareRequest, arguments)

        read = trace.note(
            self._policy.authorize_read(ctx, capability, request.resource, request.operation)
        )
        if not read.allowed:
            raise PelError(ErrorCode.POLICY_DENIED, read.reason)

        # Authorize the release before running anything: no computation for an output
        # that could never be released.
        release = trace.note(
            self._policy.allow_release(ctx, capability, request.resource, ReleaseFormat.BOOLEAN)
        )
        if not release.allowed:
            raise PelError(ErrorCode.RELEASE_DENIED, release.reason)

        computation = self._store.aggregate(
            tenant_id=ctx.tenant_id,
            field=request.parameters.field,
            department=request.parameters.department,
        )
        envelope = self._release_guard.release_predicate(
            request=request, computation=computation, decision=release
        )
        trace.release_format = envelope.release.format
        disclosure = Disclosure(
            ctx=ctx,
            capability=capability,
            capability_version=COMPARE_PRIVATELY.version,
            adapter_id=self._store.adapter_id,
            resource=request.resource,
            operation=request.operation,
            field=request.parameters.field,
            members=computation.members,
            decision=release,
            decision_ids=tuple(trace.decision_ids),
            policy_hash=self._policy_hash,
        )
        # The output check runs before the release is recorded (R39): a result that could never
        # leave must not spend budget, get a receipt or be audited as released.
        self._precheck_release(capability, envelope)
        released = self._committer.commit(
            disclosure,
            envelope,
            lambda receipt_id: self._event("call", "allowed", ctx, trace, None, receipt_id),
        )
        trace.audited = True
        return released.model_dump(mode="json")

    # --- audit -------------------------------------------------------------

    def _event(
        self,
        action: str,
        outcome: str,
        ctx: TrustedContext | None,
        trace: _Trace,
        error: PelError | None,
        receipt_id: str | None = None,
    ) -> AuditEvent:
        return AuditEvent.model_validate(
            {
                "event_id": new_event_id(),
                "at": self._clock(),
                "action": action,
                "outcome": outcome,
                **identity_fields(ctx),
                "capability": trace.capability,
                "error_code": error.code if error else None,
                "reason": error.reason if error else None,
                "policy_id": trace.policy_id,
                "decision_ids": tuple(trace.decision_ids),
                "release_format": trace.release_format if receipt_id else None,
                "receipt_id": receipt_id,
            }
        )

    def _record(
        self,
        action: str,
        outcome: str,
        ctx: TrustedContext | None,
        trace: _Trace,
        error: PelError | None,
    ) -> None:
        self._audit.record(self._event(action, outcome, ctx, trace, error))

    def would_allow(self, ctx: TrustedContext | None, name: str, arguments: Arguments) -> bool:
        """Policy dry run for a planned step (PCAD feasibility): execution, then for the data
        capabilities read and release in their own format. Runs nothing, releases nothing."""
        try:
            if ctx is None or not ctx.is_active(self._clock()):
                return False
            if self._registry.get(name) is None:
                return False
            if not self._policy.allow_execution(ctx, name).allowed:
                return False
            definition = self._registry.get(name)
            if (
                definition is not None
                and definition.side_effect is not SideEffectClass.NONE
                and (
                    definition.side_effect is not SideEffectClass.PRIVATE_WRITE
                    or not self._policy.authorize_effect(ctx, name).allowed
                )
            ):
                return False  # a write needs write authority here too (R40)
            if name in (COMPUTE_PRIVATELY.name, COMPARE_PRIVATELY.name):
                model = AggregateRequest if name == COMPUTE_PRIVATELY.name else CompareRequest
                request = parse_arguments(model, arguments)
                form = (
                    ReleaseFormat.AGGREGATE if name == COMPUTE_PRIVATELY.name
                    else ReleaseFormat.BOOLEAN
                )  # fmt: skip
                read = self._policy.authorize_read(ctx, name, request.resource, request.operation)
                release = self._policy.allow_release(ctx, name, request.resource, form)
                return read.allowed and release.allowed
            return True
        except Exception:
            return False

    def record_step(
        self,
        ctx: TrustedContext | None,
        capability: str,
        outcome: str,
        error_code: ErrorCode | None = None,
    ) -> None:
        """Audit one workflow step that ran outside ``call`` (an adapter-backed node, P6.1).
        Metadata only, like every other audit event."""
        trace = _Trace()
        trace.capability = capability
        # A denial is a policy outcome; anything else is a failed step, not a policy answer (R26).
        reason = (
            ReasonCode.NO_MATCHING_POLICY
            if error_code is ErrorCode.POLICY_DENIED
            else ReasonCode.STEP_FAILED
        )
        error = PelError(error_code, reason) if error_code is not None else None
        self._record("call", outcome, ctx, trace, error)

    def _record_quietly(
        self,
        action: str,
        outcome: str,
        ctx: TrustedContext | None,
        trace: _Trace,
        error: PelError,
    ) -> None:
        """Audit a denial. The request is already denied, so an audit failure changes nothing
        for the caller; it is reported to the operator log by type only."""
        try:
            self._record(action, outcome, ctx, trace, error)
        except Exception as failure:
            _logger.error("audit write failed: %s", type(failure).__name__)
