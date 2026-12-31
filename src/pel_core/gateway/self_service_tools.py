"""Self-service tool handlers (F1, ADR-0033).

They run behind ``GatewayService._dispatch`` like every tool (Cedar decides who calls them; the
output is checked against its closed schema). Each answers only about the caller: a receipt that
is not theirs, a model behind no tool of theirs, or a release they may not receive is reported
exactly like one that does not exist.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, Protocol, cast

from pydantic import Field, JsonValue
from sqlalchemy import Engine, text

from pel_core.adapters.contracts import SupportLabel
from pel_core.clock import utc_now
from pel_core.errors import PelError
from pel_core.forecast import CAPABILITY_APPS, TOOL_JOBS, Forecast
from pel_core.guard import parse_arguments
from pel_core.models import MODELS, SPEECH_APP, model
from pel_core.policy.engine import PolicyEngine
from pel_core.receipts import SignedReceipt, verify_receipt
from pel_core.registry.builtin import COMPARE_PRIVATELY, COMPUTE_PRIVATELY
from pel_core.schemas import (
    CapabilityDefinition,
    Contract,
    ErrorCode,
    ReasonCode,
    ReleaseFormat,
    SideEffectClass,
    TrustedContext,
)

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from pel_core.adapters.lifecycle import LifecycleManager
    from pel_core.ledger.committer import MemoryReleaseCommitter

Payload = dict[str, JsonValue]
Visible = Callable[[TrustedContext], tuple[CapabilityDefinition, ...]]

RELEASES = (
    (COMPUTE_PRIVATELY, ReleaseFormat.AGGREGATE),
    (COMPARE_PRIVATELY, ReleaseFormat.BOOLEAN),
)
"""The private releases a person may receive, each with its one release format."""

_PROBLEMS = {
    "body is not JSON": "not_canonical",
    "body is not in canonical form": "not_canonical",
    "unknown receipt format": "unknown_format",
    "receipt id or key id does not match the body": "mismatched_ids",
    "unknown signing key": "unknown_signing_key",
    "signature does not verify": "bad_signature",
    "response names a different receipt": "response_names_other_receipt",
    "response does not match the signed digest": "response_mismatch",
}


class _NoArguments(Contract):
    pass


class VerifyRequest(Contract):
    receipt_id: Annotated[str, Field(pattern=r"^rcpt-[0-9a-f]{32}$")]
    response_json: Annotated[str | None, Field(min_length=2, max_length=16384)] = None


class ModelRequest(Contract):
    model: Annotated[str, Field(min_length=1, max_length=64)]


class _JobsQuery(Contract):
    state: Literal["active", "finished", "all"] = "all"


_CODE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_SUBJECT = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class Sources(Protocol):
    """What the self-service tools read from the ledger, for one caller at a time."""

    def budget_used(self, ctx: TrustedContext, resource: str) -> int: ...
    def grant_expires_at(self, ctx: TrustedContext) -> datetime | None: ...
    def receipt(self, receipt_id: str) -> SignedReceipt | None: ...
    def my_jobs(self, ctx: TrustedContext, which: str) -> list[Any]: ...
    def my_approvals(self, ctx: TrustedContext) -> list[Any]: ...


_ACTIVE = ("queued", "running", "retry_wait", "cancel_requested")
_MY_JOBS = text(
    """
    SELECT id, capability, state, created_at, updated_at, attempts, error_code FROM pel.jobs
    WHERE tenant_id = :t AND user_id = :u AND agent_id IS NOT DISTINCT FROM :a
      AND (:which = 'all' OR (:which = 'active') = (state = ANY(:active)))
    ORDER BY created_at DESC, id LIMIT 50
    """
)
_MY_APPROVALS = text(
    """
    SELECT id, scope->>'action' AS action, scope->>'workflow' AS workflow,
           scope->>'repository' AS repository, scope->>'target' AS target,
           scope->>'effect' AS effect, scope->>'api' AS api, requested_at, expires_at,
           decision, decided_at, used_at, uses, max_uses
    FROM pel.approvals
    WHERE tenant_id = :t AND user_id = :u AND agent_id IS NOT DISTINCT FROM :a
    ORDER BY requested_at DESC, id LIMIT 50
    """
)
"""Only the caller's rows, newest first; never a job's request or result, never an approval's
inputs or text (W4, ADR-0039)."""


class PostgresSources:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def budget_used(self, ctx: TrustedContext, resource: str) -> int:
        # The same count the release transaction uses (``_BUDGET``): this grant, this person.
        with self._engine.connect() as db:
            return int(db.execute(text(
                "SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g "
                "AND user_id = :u AND resource_id = :r"
            ), {"g": ctx.grant_id, "u": ctx.user_id, "r": resource}).scalar_one())  # fmt: skip

    def grant_expires_at(self, ctx: TrustedContext) -> datetime | None:
        if ctx.grant_id is None:
            return None
        with self._engine.connect() as db:
            found = db.execute(text(
                "SELECT expires_at FROM pel.grants WHERE id = :g AND user_id = :u "
                "AND revoked_at IS NULL"
            ), {"g": ctx.grant_id, "u": ctx.user_id}).scalar_one_or_none()  # fmt: skip
        return cast("datetime | None", found)

    def my_jobs(self, ctx: TrustedContext, which: str) -> list[Any]:
        with self._engine.connect() as db:
            return list(db.execute(_MY_JOBS, {"t": ctx.tenant_id, "u": ctx.user_id,
                                              "a": ctx.agent_id, "which": which,
                                              "active": list(_ACTIVE)}).all())  # fmt: skip

    def my_approvals(self, ctx: TrustedContext) -> list[Any]:
        with self._engine.connect() as db:
            return list(db.execute(_MY_APPROVALS, {"t": ctx.tenant_id, "u": ctx.user_id,
                                                   "a": ctx.agent_id}).all())  # fmt: skip

    def receipt(self, receipt_id: str) -> SignedReceipt | None:
        with self._engine.connect() as db:
            row = db.execute(text(
                "SELECT receipt_id, key_id, body_canonical, signature FROM pel.release_receipts "
                "WHERE receipt_id = :r"
            ), {"r": receipt_id}).first()  # fmt: skip
        return None if row is None else SignedReceipt(*row)


class MemorySources:
    """Test mode: the in-memory committer's ledger."""

    def __init__(self, committer: MemoryReleaseCommitter) -> None:
        self._committer = committer
        self.jobs: list[Any] = []
        self.approvals: list[Any] = []
        """Test mode has no job store or approvals table: rows set by unit tests."""

    def budget_used(self, ctx: TrustedContext, resource: str) -> int:
        return sum(
            1 for disclosure, _ in self._committer.events
            if disclosure.ctx.grant_id == ctx.grant_id and disclosure.ctx.user_id == ctx.user_id
            and disclosure.resource == resource
        )  # fmt: skip

    def grant_expires_at(self, ctx: TrustedContext) -> datetime | None:
        return None  # test-mode grants live only in the token

    def receipt(self, receipt_id: str) -> SignedReceipt | None:
        found = self._committer.receipts.get(receipt_id)
        return found if isinstance(found, SignedReceipt) else None

    def my_jobs(self, ctx: TrustedContext, which: str) -> list[Any]:
        return [r for r in self.jobs if (r.tenant_id, r.user_id) == (ctx.tenant_id, ctx.user_id)]

    def my_approvals(self, ctx: TrustedContext) -> list[Any]:
        return [r for r in self.approvals
                if (r.tenant_id, r.user_id) == (ctx.tenant_id, ctx.user_id)]  # fmt: skip


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.strftime("%Y-%m-%dT%H:%M:%SZ")


SPEECH_SUPPORT = SupportLabel.DEVICE_VERIFIED
"""``tests/services/test_a1_speech_device.py`` on this Spark (ADR-0050)."""


class SelfServiceTools:
    def __init__(
        self,
        policy: PolicyEngine,
        sources: Sources,
        public_keys: Mapping[str, Ed25519PublicKey],
        *,
        lifecycle: LifecycleManager | None = None,
        forecast: Forecast | None = None,
        emergency_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self._policy = policy
        self._sources = sources
        self._keys = dict(public_keys)
        self._lifecycle = lifecycle
        self._forecast = forecast
        self._emergency_stop = emergency_stop
        self._visible: Visible = lambda ctx: ()  # nothing until the service binds itself (S1)

    def bind(self, visible: Visible) -> None:
        self._visible = visible

    def _tools(self, ctx: TrustedContext) -> dict[str, CapabilityDefinition]:
        return {d.name: d for d in self._visible(ctx)}

    # --- list_my_jobs and list_my_approvals (W4, ADR-0039) -----------------------------------

    def list_my_jobs(self, ctx: TrustedContext, arguments: Any) -> Payload:
        asked = parse_arguments(_JobsQuery, arguments)
        from pel_core.gateway.job_tools import JOB_POLICY_NAMES

        jobs: list[JsonValue] = []
        for r in self._sources.my_jobs(ctx, asked.state):
            code = r.error_code if r.error_code and _CODE.fullmatch(r.error_code) else None
            jobs.append({
                "job_id": r.id, "tool": JOB_POLICY_NAMES.get(r.capability, r.capability),
                "state": r.state, "created_at": _time(r.created_at),
                "updated_at": _time(r.updated_at), "attempts": int(r.attempts), "error_code": code,
            })  # fmt: skip
        return {"jobs": jobs}

    def list_my_approvals(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        now = utc_now()
        listed: list[JsonValue] = []
        for r in self._sources.my_approvals(ctx):
            if r.workflow:
                kind, subject = "workflow", r.workflow
            elif r.action == "apply_code_change":
                kind, subject = "code_change", r.repository
            elif r.action == "execute_browser_task":
                kind, subject = "browser_task", r.target
            elif r.action == "automation_action":
                kind, subject = "browser_action", r.effect
            elif r.action == "send_agent_notification":
                kind, subject = "notification", "owner_chat"
            elif r.action == "invoke_private_api":
                kind, subject = "private_api_call", r.api
            else:
                kind, subject = "other", None
            if r.decision == "denied":
                state = "denied"
            elif r.decision == "approved":
                state = (
                    "used"
                    # A single approval records when it was used; only a standing one counts.
                    if r.used_at is not None or r.uses >= r.max_uses
                    else "expired"
                    if r.expires_at <= now
                    else "approved"
                )
            else:
                state = "expired" if r.expires_at <= now else "pending"
            if subject is not None and not _SUBJECT.fullmatch(str(subject)):
                subject = None
            listed.append({
                "approval_id": r.id, "kind": kind, "subject": subject, "state": state,
                "requested_at": _time(r.requested_at), "expires_at": _time(r.expires_at),
                "decided_at": _time(r.decided_at),
                "uses": max(int(r.uses), int(r.used_at is not None)), "max_uses": int(r.max_uses),
            })  # fmt: skip
        return {"approvals": listed}

    # --- get_my_permissions -----------------------------------------------------------

    def get_my_permissions(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        tools: list[JsonValue] = [
            {"name": d.name,
             "kind": "read-only" if d.side_effect is SideEffectClass.NONE else "write"}
            for d in sorted(self._tools(ctx).values(), key=lambda d: d.name)
        ]  # fmt: skip
        return {
            "user_id": ctx.user_id,
            "tenant_id": ctx.tenant_id,
            "roles": cast("list[JsonValue]", sorted(ctx.roles)),
            "device_enrolled": ctx.device_enrolled,
            "recipient_profile": ctx.recipient_profile.value,
            "purpose": ctx.purpose,
            "grant_id": ctx.grant_id,
            "grant_expires_at": _time(self._sources.grant_expires_at(ctx)),
            "session_expires_at": _time(ctx.expires_at),
            "agent_id": ctx.agent_id,
            "acting_for": ctx.delegation_parent,
            "tools": tools,
        }

    # --- get_disclosure_status --------------------------------------------------------

    def get_disclosure_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        visible = self._tools(ctx)
        releases: list[JsonValue] = []
        for definition, release_format in RELEASES:
            if definition.name not in visible or ctx.grant_id is None:
                continue
            schema = cast("dict[str, Any]", definition.input_schema)
            for resource in schema["properties"]["resource"]["enum"]:
                decision = self._policy.allow_release(ctx, definition.name, resource,
                                                      release_format)  # fmt: skip
                contract = decision.output_contract
                if not decision.allowed or contract is None or decision.policy_id is None:
                    continue
                floor, budget = contract.minimum_group_size, contract.max_releases_per_grant
                if floor is None or budget is None:
                    continue  # such a release is refused anyway (GUARD_UNAVAILABLE)
                used = self._sources.budget_used(ctx, resource)
                releases.append({
                    "tool": definition.name, "resource": resource,
                    "format": release_format.value, "policy_id": decision.policy_id,
                    "minimum_group_size": floor, "releases_per_grant": budget,
                    "used_by_this_grant": used, "remaining": max(0, budget - used),
                    "yes_no_per_cohort": (contract.max_predicates_per_cohort
                                          if release_format is ReleaseFormat.BOOLEAN else None),
                })  # fmt: skip
        return {"grant_id": ctx.grant_id, "releases": releases}

    # --- verify_receipt ----------------------------------------------------------------

    def verify_receipt(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(VerifyRequest, arguments, max_bytes=20_000)
        answer: Payload = {
            "receipt_id": request.receipt_id, "valid": False, "problem": "not_found",
            "issued_at": None, "capability": None, "policy_id": None, "release_format": None,
            "response_checked": False,
        }  # fmt: skip
        stored = self._sources.receipt(request.receipt_id)
        if stored is None or not self._issued_to(ctx, stored):
            return answer  # someone else's receipt looks exactly like none at all
        envelope: Mapping[str, Any] | None = None
        if request.response_json is not None:
            try:
                parsed = json.loads(request.response_json)
            except ValueError:
                parsed = None
            if not isinstance(parsed, dict):
                return answer | {"problem": "response_unreadable"}
            envelope = parsed
        result = verify_receipt(stored, self._keys, envelope=envelope)
        body = result.body or {}
        problem = None if result.ok else _PROBLEMS.get(result.problem or "", "bad_signature")
        return answer | {
            "valid": result.ok,
            "problem": problem,
            "issued_at": _short(body.get("issued_at")),
            "capability": _match(_TOOL, body.get("capability")),
            "policy_id": _match(_ID, body.get("policy_id")),
            "release_format": _match(_FORMAT, body.get("release_format")),
            "response_checked": envelope is not None and result.ok,
        }

    @staticmethod
    def _issued_to(ctx: TrustedContext, stored: SignedReceipt) -> bool:
        try:  # our own stored body: who it was issued to decides whether the caller sees it
            body = json.loads(stored.body_canonical)
        except ValueError:
            return False
        return (
            isinstance(body, dict)
            and body.get("tenant_id") == ctx.tenant_id
            and body.get("user_id") == ctx.user_id
        )

    # --- list_models and get_model_status ----------------------------------------------

    def _models(self, ctx: TrustedContext) -> list[tuple[Any, list[str]]]:
        visible = self._tools(ctx)
        found = []
        for entry in MODELS:
            tools = [t for t in entry.tools if t in visible]
            if entry.application == SPEECH_APP:  # its tools exist only where it is installed
                if tools:
                    found.append((entry, tools))
            elif tools and self._lifecycle is not None and self._lifecycle.has(entry.application):
                found.append((entry, tools))
        return found

    def list_models(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        listed: list[JsonValue] = []
        for entry, tools in self._models(ctx):
            if entry.application == SPEECH_APP:
                support = SPEECH_SUPPORT
            elif self._lifecycle is None:  # _models lists no application without one
                continue
            else:
                support = self._lifecycle.adapter(entry.application).manifest().support
            listed.append({
                "id": entry.id, "application": entry.application, "kind": entry.kind,
                "licence": entry.licence, "support": support.value,
                "tools": cast("list[JsonValue]", tools),
            })  # fmt: skip
        return {"models": listed}

    def get_model_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(ModelRequest, arguments)
        entry = model(request.model)
        if entry is None:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        mine = {e.id for e, _ in self._models(ctx)}
        if entry.id in mine and entry.application == SPEECH_APP:  # loaded by each step (~1 s)
            return {"model": entry.id, "application": entry.application, "state": "ready",
                    "reason": "loaded_when_used"}  # fmt: skip
        if entry.id not in mine or self._lifecycle is None:
            return {"model": entry.id, "application": None, "state": "unavailable",
                    "reason": "not_found"}  # fmt: skip
        state, reason = self._lifecycle.outlook(entry.application)
        return {"model": entry.id, "application": entry.application, "state": state,
                "reason": _match(_REASON, reason) or "unknown"}  # fmt: skip

    # --- get_system_status --------------------------------------------------------------

    def get_system_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        stopped = self._emergency_stop()
        loads: dict[str, str | None] = {}
        tools: list[JsonValue] = []
        degraded = False
        for name in sorted(self._tools(ctx)):
            job = TOOL_JOBS.get(name, name)
            if job not in CAPABILITY_APPS:
                tools.append({"tool": name, "application": "none", "pool_load": None})
                continue
            if self._forecast is None:
                tools.append({"tool": name, "application": "unknown", "pool_load": None})
                continue
            application = self._forecast.app_outlook(job)[0]
            if job not in loads:
                loads[job] = self._forecast.pool_load(job)
            degraded = degraded or application == "unavailable"
            tools.append({"tool": name, "application": application, "pool_load": loads[job]})
        gpu_hot = None if self._forecast is None else self._forecast.gpu_hot()
        state = "stopped" if stopped else "degraded" if degraded else "ok"
        return {"state": state, "emergency_stop": stopped, "gpu_hot": gpu_hot, "tools": tools}


_TOOL = re.compile(r"^[a-z][a-z0-9_]{2,63}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_FORMAT = re.compile(r"^[a-z_]{1,32}$")
_REASON = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


def _match(pattern: re.Pattern[str], value: object) -> str | None:
    """A stored identifier, kept only if it has the declared shape (never free text)."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _short(value: object) -> str | None:
    """A receipt's issue time to the second (``...SS.ffffffZ`` → ``...SSZ``)."""
    if not isinstance(value, str) or len(value) < 20:
        return None
    return value[:19] + "Z"
