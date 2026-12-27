"""The operator console (P8): a separate process with admin authority only (ADR-0018).

It runs on 127.0.0.1 with its own database role (``pel_console``: registry, job metadata, app
state, audit, approval decisions; no finance data, payloads, receipts or artifacts) and its own
Keycloak client. The MCP gateway never holds this authority, and this process never holds data
authority. Every API action is authorized through Cedar for the signed-in operator, scoped to the
operator's tenant, and refused actions are audited. Approvals: an operator may decide a pending,
unexpired request of their own tenant, never their own. The policy playground evaluates a
hypothetical request against the loaded policies in a separate engine; it reads nothing and
changes nothing.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio
from pydantic import Field, ValidationError
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from pel_core.audit.chain import ChainCheck, verify_chain
from pel_core.audit.log import AuditEvent, new_event_id
from pel_core.audit.postgres import PostgresAuditLog, read_chain
from pel_core.budgets import DiskGuard
from pel_core.clock import Clock, utc_now
from pel_core.orchestration.view import OrchestratorView
from pel_core.policy import CedarPolicyEngine
from pel_core.schemas import (
    Contract,
    ErrorCode,
    PolicyCheck,
    ReasonCode,
    RecipientProfile,
    ReleaseFormat,
    TrustedContext,
)
from pel_core.system import SystemProbe, as_json
from pel_core.system.alerts import as_dicts as alert_dicts
from pel_core.system.alerts import evaluate
from pel_core.system.metrics import OPERATIONS, operational_text, prometheus_text
from pel_core.web.body import read_limited
from pel_core.web.failclosed import FailClosed
from pel_core.web.session import SessionStore
from pel_core.web.signin import SECURITY_HEADERS, Handler, SignIn, error, json_response

_logger = logging.getLogger("pel.console")

SESSION_COOKIE = "pel_console_session"
STATE_COOKIE = "pel_console_state"
JOB_LIMIT = 100
AUDIT_FULL_CHECK = timedelta(minutes=10)
"""The console re-verifies the whole audit chain at least this often (R24)."""
ACTIONS = ("console_status", "console_jobs", "console_audit", "console_approvals",
           "console_decide", "console_simulate", "console_registry", "console_revoke",
           "console_system", "console_alerts", "console_operate")  # fmt: skip
SNAPSHOT_SECONDS = 15.0
APP_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
TARGETED_COMMANDS = ("unload_app", "drain_worker", "restart_worker")
LINEAGE_NODE = re.compile(r"^(art|doc|rcpt|job)-[0-9a-f]{32}$")
MAX_WORKERS = 64
DECISION_BODY_BYTES = 4096
"""An approval decision or a policy simulation: a few small fields (W6: bounded before reading)."""
ORCHESTRATOR_VIEWS = ("status", "nodes", "workers", "containers", "workloads", "metrics")
"""A measured snapshot is reused this long (E1.2), so open pages do not re-measure."""


_MACHINE_INCIDENTS = text(
    "SELECT kind, count(*) AS n FROM pel.security_incidents "
    "WHERE at > now() - interval '24 hours' GROUP BY 1"
)
_TENANT_INCIDENTS = text(
    "SELECT kind, count(*) AS n FROM pel.security_incidents "
    "WHERE at > now() - interval '24 hours' AND (tenant_id = :t OR tenant_id IS NULL) GROUP BY 1"
)


class Decision(Contract):
    decision: Literal["approved", "denied"]


class Simulation(Contract):
    """A hypothetical request for the policy playground. Nothing in it is trusted or stored."""

    check: PolicyCheck
    capability: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    roles: Annotated[list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]],
                     Field(max_length=8)]  # fmt: skip
    recipient_profile: RecipientProfile = RecipientProfile.EXTERNAL_SAFE
    device_enrolled: bool = True
    agent: bool = False
    sponsor_roles: Annotated[
        list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]],
        Field(max_length=8, default_factory=list),
    ]
    """With ``agent``: the roles of the person the agent acts for. The gateway evaluates an agent
    and its sponsor and allows only what both may do, so the playground needs both (R08)."""
    purpose: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")] | None = None
    resource: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")] | None = None
    operation: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")] | None = None
    release_format: ReleaseFormat | None = None


_json = json_response
_error = error


def host_memory(meminfo: Path = Path("/proc/meminfo")) -> dict[str, int] | None:
    """Measured now from the kernel, in MiB; never estimated."""
    try:
        fields = dict(
            line.split(":", 1) for line in meminfo.read_text().splitlines() if ":" in line
        )
        return {
            "total_mib": int(fields["MemTotal"].split()[0]) // 1024,
            "available_mib": int(fields["MemAvailable"].split()[0]) // 1024,
        }
    except (OSError, KeyError, ValueError):
        return None


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


@dataclass
class Console:
    engine: Engine
    signin: SignIn
    policy: CedarPolicyEngine
    playground: CedarPolicyEngine
    audit: PostgresAuditLog
    clock: Clock = utc_now
    static_dir: Path | None = None
    probe: SystemProbe = field(default_factory=SystemProbe)
    orchestration: OrchestratorView | None = None
    disk: DiskGuard | None = None
    catalog: Callable[[], dict[str, Any]] | None = None
    """Definitions, limits and benchmark summaries (``pel_core.catalog``): no data (R35)."""
    """The data disk's free space against the admission floor, for monitoring."""
    """Orchestration views (E6, ADR-0028): Docker and, in orchestrated mode, K3s, read only."""
    """Measured system state (E1, ADR-0020): read-only."""
    _snapshot: tuple[float, dict[str, Any]] | None = field(default=None, repr=False)
    _snapshot_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _audit_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _audit_verified: tuple[int, str, int, datetime] | None = field(default=None, repr=False)
    """(last verified seq, its hash, rows verified, time of the last full check)."""

    @property
    def sessions(self) -> SessionStore:
        return self.signin.sessions

    # --- plumbing -----------------------------------------------------------------------------

    def _record(
        self, ctx: TrustedContext, action: str, outcome: Literal["allowed", "denied"],
        reason: ReasonCode | None = None,
    ) -> None:  # fmt: skip
        self.audit.record(
            AuditEvent(
                event_id=new_event_id(), at=self.clock(), action="call", outcome=outcome,
                user_id=ctx.user_id, tenant_id=ctx.tenant_id, client_id=ctx.client_id,
                session_id=ctx.session_id, capability=action,
                error_code=None if outcome == "allowed" else ErrorCode.POLICY_DENIED,
                reason=reason,
            )
        )  # fmt: skip

    def guarded(
        self, action: str, *, writes: bool = False
    ) -> Callable[[Handler], Callable[[Request], Awaitable[Response]]]:
        """Session → registry identity → Cedar for ``action``; CSRF and Origin for writes.
        Every refusal of a signed-in caller is audited."""

        def refused(ctx: TrustedContext, why: str) -> None:
            reason = (
                ReasonCode.INVALID_INPUT
                if why == "csrf"
                else self.policy.allow_execution(ctx, action).reason
            )
            self._record(ctx, action, "denied", reason)

        return self.signin.guarded(
            lambda ctx: self.policy.allow_execution(ctx, action).allowed, refused, writes=writes
        )

    def session(self, request: Request) -> Response:
        found = self.signin.identify(request)
        if found is None:
            return _error("sign_in_required", 401)
        session, ctx = found
        allowed = [a for a in ACTIONS if self.policy.allow_execution(ctx, a).allowed]
        return _json(
            {
                "user_id": ctx.user_id,
                "tenant_id": ctx.tenant_id,
                "roles": sorted(ctx.roles),
                "csrf": session.csrf,
                "allowed": allowed,
            }
        )

    # --- operator views -------------------------------------------------------------------------

    def status(self, request: Request, ctx: TrustedContext) -> Response:
        with self.engine.connect() as db:
            apps = db.execute(text(
                "SELECT app_id, state, failures, updated_at FROM pel.app_instances ORDER BY app_id"
            )).all()  # fmt: skip
            reserved = db.execute(text(
                "SELECT holder_kind, count(*) AS n, coalesce(sum(memory_mib), 0) AS mib "
                "FROM pel.reservations WHERE released_at IS NULL AND expires_at > now() "
                "GROUP BY holder_kind ORDER BY holder_kind"
            )).all()  # fmt: skip
            jobs = db.execute(text(
                "SELECT state, count(*) AS n FROM pel.jobs WHERE tenant_id = :t "
                "AND created_at > now() - interval '24 hours' GROUP BY state ORDER BY state"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
            # Refusals, errors and releases in this tenant over the last 24 hours (blueprint 22
            # overview; R33): what an operator needs to notice trouble, counts only, no payloads.
            outcomes = db.execute(text(
                "SELECT body_canonical::jsonb ->> 'outcome' AS outcome, "
                "coalesce(body_canonical::jsonb ->> 'reason', '-') AS reason, count(*) AS n "
                "FROM pel.audit_events WHERE at > now() - interval '24 hours' "
                "AND (body_canonical::jsonb ->> 'tenant_id') = :t "
                "AND (body_canonical::jsonb ->> 'outcome') IN ('denied', 'error') "
                "GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
            releases = db.execute(text(
                "SELECT count(*) FROM pel.audit_events WHERE at > now() - interval '24 hours' "
                "AND (body_canonical::jsonb ->> 'tenant_id') = :t "
                "AND (body_canonical::jsonb ->> 'receipt_id') IS NOT NULL"
            ), {"t": ctx.tenant_id}).scalar_one()  # fmt: skip
            stop = db.execute(text(
                "SELECT active, since, set_by FROM pel.emergency_state"
            )).first()  # fmt: skip
        return _json({
            "measured_at": self.clock().isoformat(),
            # F1 (ADR-0033): machine-wide; only the owner lifts it (pelctl resume).
            "emergency_stop": {"active": bool(stop.active), "since": _iso(stop.since),
                               "set_by": stop.set_by} if stop is not None else None,
            "host_memory": host_memory(),
            "applications": [
                {"app_id": a.app_id, "state": a.state, "failures": a.failures,
                 "updated_at": _iso(a.updated_at)} for a in apps
            ],
            "reservations": [{"kind": r.holder_kind, "count": r.n, "memory_mib": int(r.mib)}
                             for r in reserved],
            "jobs_last_24h": {j.state: j.n for j in jobs},
            "releases_last_24h": int(releases),
            "refusals_last_24h": [
                {"outcome": o.outcome, "reason": o.reason, "count": o.n} for o in outcomes
            ],
        })  # fmt: skip

    def jobs(self, request: Request, ctx: TrustedContext) -> Response:
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, user_id, agent_id, capability, pool, priority, state, "
                "attempts - deferrals AS attempts, error_code, "
                "created_at, updated_at FROM pel.jobs WHERE tenant_id = :t "
                "ORDER BY created_at DESC LIMIT :n"
            ), {"t": ctx.tenant_id, "n": JOB_LIMIT}).all()  # fmt: skip
        return _json({"jobs": [
            {"job_id": r.id, "user_id": r.user_id, "agent_id": r.agent_id,
             "capability": r.capability, "pool": r.pool, "priority": r.priority,
             "state": r.state, "attempts": r.attempts,
             "error_code": r.error_code, "created_at": _iso(r.created_at),
             "updated_at": _iso(r.updated_at)} for r in rows
        ]})  # fmt: skip

    def lineage(self, request: Request, ctx: TrustedContext) -> Response:
        """F1 (ADR-0033): what an artifact, document, receipt or job came from and led to, one
        job away in each direction, in the operator's tenant. Ids, kinds and labels only."""
        node = request.path_params["node_id"]
        if not LINEAGE_NODE.fullmatch(node):
            return _error("invalid_request", 400)
        with self.engine.connect() as db:
            jobs = [node] if node.startswith("job-") else list(db.execute(text(
                "SELECT DISTINCT job_id FROM pel.lineage_edges WHERE node_id = :n "
                "AND tenant_id = :t LIMIT 50"
            ), {"n": node, "t": ctx.tenant_id}).scalars())  # fmt: skip
            rows = db.execute(text(
                "SELECT job_id, capability, direction, node_kind, node_id, label, at "
                "FROM pel.lineage_edges WHERE tenant_id = :t AND job_id = ANY(:jobs) "
                "ORDER BY at, id LIMIT 500"
            ), {"t": ctx.tenant_id, "jobs": jobs}).all()  # fmt: skip
        return _json({"node": node, "edges": [
            {"job_id": r.job_id, "capability": r.capability, "direction": r.direction,
             "kind": r.node_kind, "id": r.node_id, "label": r.label, "at": _iso(r.at)}
            for r in rows
        ]})  # fmt: skip

    def approvals(self, request: Request, ctx: TrustedContext) -> Response:
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, user_id, agent_id, scope, requested_at, expires_at, decision, "
                "decided_by, decided_at, used_at, (expires_at > now()) AS live "
                "FROM pel.approvals WHERE tenant_id = :t ORDER BY requested_at DESC LIMIT 50"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
        return _json({"approvals": [
            {"approval_id": r.id, "user_id": r.user_id, "agent_id": r.agent_id,
             "scope": r.scope, "requested_at": _iso(r.requested_at),
             "expires_at": _iso(r.expires_at), "decision": r.decision,
             "decided_by": r.decided_by, "decided_at": _iso(r.decided_at),
             "used": r.used_at is not None,
             "pending": r.decision is None and bool(r.live),
             "yours": r.user_id == ctx.user_id} for r in rows
        ]})  # fmt: skip

    async def decide(self, request: Request, ctx: TrustedContext) -> Response:
        raw = await read_limited(request, DECISION_BODY_BYTES)
        if raw is None:
            return _error("too_large", 413)
        return await anyio.to_thread.run_sync(self._decide, request, ctx, raw)

    def _decide(self, request: Request, ctx: TrustedContext, raw: bytes) -> Response:
        approval_id = request.path_params["approval_id"]
        try:
            body = Decision.model_validate_json(raw)
        except ValidationError:
            return _error("invalid_input", 400)
        with self.engine.begin() as db:
            row = db.execute(text(
                "SELECT user_id, decision, (expires_at > now()) AS live FROM pel.approvals "
                "WHERE id = :id AND tenant_id = :t FOR UPDATE"
            ), {"id": approval_id, "t": ctx.tenant_id}).first()  # fmt: skip
            if row is None:
                outcome: tuple[str, int] | None = ("not_found", 404)
            elif row.user_id == ctx.user_id:
                outcome = ("self_approval", 403)
            elif row.decision is not None or not row.live:
                outcome = ("not_pending", 409)
            else:
                db.execute(text(
                    "UPDATE pel.approvals SET decision = :d, decided_by = :by, decided_at = now() "
                    "WHERE id = :id AND decision IS NULL"
                ), {"d": body.decision, "by": ctx.user_id, "id": approval_id})  # fmt: skip
                outcome = None
        if outcome is not None:
            self._record(ctx, "console_decide", "denied", ReasonCode.EXPLICIT_DENY)
            return _error(*outcome)
        self._record(ctx, "console_decide", "allowed")
        return _json({"approval_id": approval_id, "decision": body.decision})

    def audit_view(self, request: Request, ctx: TrustedContext) -> Response:
        intact = self._audit_check()
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT body_canonical FROM pel.audit_events "
                "WHERE (body_canonical::jsonb ->> 'tenant_id') = :t ORDER BY seq DESC LIMIT 100"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
        events: list[dict[str, Any]] = []
        for row in rows:  # only this operator's tenant, newest first
            body: Mapping[str, Any] = json.loads(row.body_canonical)
            events.append({key: body.get(key) for key in (
                "at", "action", "outcome", "user_id", "client_id", "capability", "error_code",
                "reason", "release_format", "receipt_id")})  # fmt: skip
        return _json({"chain_intact": intact.ok, "chain_length": intact.rows, "events": events})

    def _audit_check(self) -> ChainCheck:
        """The chain's integrity without re-reading all of it per request (R24): new rows are
        verified from the last verified head, and the whole chain again at least every
        ``AUDIT_FULL_CHECK`` (an edit to an old row is still found then, and always by
        ``pelctl verify-audit``)."""
        with self._audit_lock:
            now = self.clock()
            last = self._audit_verified
            if last is None or now - last[3] >= AUDIT_FULL_CHECK:
                rows = list(read_chain(self.engine))
                check = verify_chain(rows)
                checked_at = now
            else:
                rows = list(read_chain(self.engine, after_seq=last[0]))
                check = verify_chain(rows, after=last[1], counted=last[2])
                checked_at = last[3]
            if check.ok:
                seq = rows[-1].seq if rows else (last[0] if last else 0)
                self._audit_verified = (seq, check.head, check.rows, checked_at)
            else:
                self._audit_verified = None  # check everything again next time
            return check

    async def simulate(self, request: Request, ctx: TrustedContext) -> Response:
        raw = await read_limited(request, DECISION_BODY_BYTES)
        if raw is None:
            return _error("too_large", 413)
        try:
            question = Simulation.model_validate_json(raw)
        except ValidationError:
            return _error("invalid_input", 400)
        if question.agent != bool(question.sponsor_roles):
            # An agent simulation needs its sponsor's roles; a person's must not have any.
            return _error("invalid_input", 400)
        now = self.clock()
        hypothetical = TrustedContext(
            user_id="user-simulated", tenant_id=ctx.tenant_id, roles=frozenset(question.roles),
            client_id="client-simulated", device_id="device-simulated",
            device_enrolled=question.device_enrolled, session_id="session-simulated",
            recipient_profile=question.recipient_profile, issued_at=now,
            expires_at=now + timedelta(minutes=1),
            policy_version=self.playground.version, purpose=question.purpose,
            grant_id="grant-simulated" if question.purpose else None,
            agent_id="agent-simulated" if question.agent else None,
            delegation_parent="user-sponsor" if question.agent else None,
            sponsor_roles=frozenset(question.sponsor_roles),
        )  # fmt: skip
        check, cap, engine = question.check, question.capability, self.playground
        if check is PolicyCheck.EXECUTION:
            decision = engine.allow_execution(hypothetical, cap)
        elif check is PolicyCheck.READ:
            decision = engine.authorize_read(hypothetical, cap, question.resource or "-",
                                             question.operation or "-")  # fmt: skip
        elif check is PolicyCheck.RELEASE:
            release = question.release_format or ReleaseFormat.AGGREGATE
            decision = engine.allow_release(hypothetical, cap, question.resource or "-", release)
        elif check is PolicyCheck.ARTIFACT_ACCESS:
            decision = engine.allow_artifact_access(hypothetical, "art-simulated")
        else:
            decision = engine.authorize_effect(hypothetical, cap)
        return _json({
            "simulated": True, "allowed": decision.allowed, "reason": decision.reason.value,
            "policy_id": decision.policy_id, "policy_version": decision.policy_version,
        })  # fmt: skip

    # --- system state, alerts and metrics (E1.2, ADR-0020) -------------------------------------

    def _measured(self) -> dict[str, Any]:
        with self._snapshot_lock:
            now = time.monotonic()
            if self._snapshot is None or now - self._snapshot[0] > SNAPSHOT_SECONDS:
                self._snapshot = (now, self.probe.snapshot())
            return self._snapshot[1]

    def _mcp_pel_state(self) -> tuple[int, list[dict[str, Any]]]:
        with self.engine.connect() as db:
            reserved = db.execute(text(
                "SELECT coalesce(sum(memory_mib), 0) FROM pel.reservations "
                "WHERE released_at IS NULL AND expires_at > now()")).scalar_one()  # fmt: skip
            apps = db.execute(text(
                "SELECT app_id, state, failures FROM pel.app_instances ORDER BY app_id"
            )).all()  # fmt: skip
        return int(reserved), [{"app_id": r.app_id, "state": r.state, "failures": r.failures}
                               for r in apps]  # fmt: skip

    def _incident_counts(self, tenant: str | None) -> dict[str, int]:
        """Severe violations of the last 24 hours by kind (codes only). With a tenant: that
        tenant's and the machine's own (no tenant), as the console shows them (remediation S3);
        without one (``/metrics``): counts for the whole machine, which name no tenant."""
        query = _MACHINE_INCIDENTS if tenant is None else _TENANT_INCIDENTS
        try:
            with self.engine.connect() as db:
                rows = db.execute(query, {"t": tenant}).all()
        except SQLAlchemyError:
            return {"unreadable": 1}  # cannot tell: say so loudly rather than report none
        return {r.kind: int(r.n) for r in rows}

    def catalog_view(self, request: Request, ctx: TrustedContext) -> Response:
        """Tools, workflows, agents, data labels, sandbox limits, settings, benchmarks."""
        if self.catalog is None:
            return _json({"error": "unavailable"}, 503)
        return _json(self.catalog())

    def incidents_view(self, request: Request, ctx: TrustedContext) -> Response:
        """The latest severe violations: codes, job and time only, never content."""
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, at, kind, capability, job_id, tenant_id, reason, quarantined "
                "FROM pel.security_incidents WHERE tenant_id = :t OR tenant_id IS NULL "
                "ORDER BY at DESC LIMIT 100"
            ), {"t": ctx.tenant_id}).mappings().all()  # fmt: skip
        return _json({"incidents": [{**dict(r), "at": r["at"].isoformat()} for r in rows]})

    def system(self, request: Request, ctx: TrustedContext) -> Response:
        snapshot = self._measured()
        reserved, apps = self._mcp_pel_state()
        return _json({**as_json(snapshot), "mcp_pel": {"reserved_mib": reserved, "apps": apps}})

    def alerts_view(self, request: Request, ctx: TrustedContext) -> Response:
        reserved, apps = self._mcp_pel_state()
        found = evaluate(self._measured(), reserved_mib=reserved, apps=apps,
                         incidents=self._incident_counts(ctx.tenant_id))  # fmt: skip
        return _json(
            {"alerts": alert_dicts(found), "rules_checked_at": self._measured()["measured_at"]}
        )

    def request_command(self, request: Request, ctx: TrustedContext) -> Response:
        """Ask the gateway to unload an application or clean up storage now (E1.3), or to scale,
        drain or restart its job workers (E6). The console only records the request; the
        gateway carries it out under its own rules."""
        action = request.path_params["action"]
        target = request.path_params.get("app_id", "")
        amount = request.path_params.get("amount")
        named = bool(target) and APP_ID.fullmatch(target) is not None
        valid = (
            (action in ("storage_cleanup", "emergency_stop") and not target and amount is None)
            or (action in TARGETED_COMMANDS and named and amount is None)
            or (action == "scale_workers" and named and isinstance(amount, int)
                and 0 <= amount <= MAX_WORKERS)
        )  # fmt: skip
        if not valid:
            self._record(ctx, "console_operate", "denied", ReasonCode.INVALID_INPUT)
            return _error("invalid_request", 400)
        command_id = f"cmd-{secrets.token_hex(16)}"
        try:
            with self.engine.begin() as db:
                db.execute(text(
                    "INSERT INTO pel.operator_commands (id, action, target, amount, tenant_id, "
                    "requested_by) VALUES (:id, :a, :t, :n, :tenant, :user)"
                ), {"id": command_id, "a": action, "t": target, "n": amount,
                    "tenant": ctx.tenant_id, "user": ctx.user_id})  # fmt: skip
        except IntegrityError:
            return _error("already_pending", 409)
        self._record(ctx, "console_operate", "allowed")
        return _json({"command_id": command_id, "status": "pending"}, status=202)

    def commands(self, request: Request, ctx: TrustedContext) -> Response:
        with self.engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, action, target, amount, requested_by, requested_at, status, outcome, "
                "counts, finished_at FROM pel.operator_commands WHERE tenant_id = :t "
                "ORDER BY requested_at DESC LIMIT 50"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
        return _json({"commands": [
            {"command_id": r.id, "action": r.action, "target": r.target or None,
             "amount": r.amount,
             "requested_by": r.requested_by, "requested_at": _iso(r.requested_at),
             "status": r.status, "outcome": r.outcome, "counts": r.counts,
             "finished_at": _iso(r.finished_at)} for r in rows]})  # fmt: skip

    def metrics(self, request: Request) -> Response:
        """Prometheus text format on loopback: measurements and counts only, never a person,
        prompt, document, token or result (ADR-0020). Unavailable readings are omitted."""
        return Response(self.metrics_text(), media_type="text/plain; version=0.0.4",
                        headers={"cache-control": "no-store"})  # fmt: skip

    def metrics_text(self) -> str:
        """Measured system state plus operational counts (final stabilization)."""
        snapshot = self._measured()
        reserved, apps = self._mcp_pel_state()
        rows: dict[str, list[Any]] = {}
        with self.engine.connect() as db:
            for name, query in OPERATIONS.items():
                try:
                    with db.begin_nested():
                        rows[name] = list(db.execute(text(query)).all())
                except SQLAlchemyError:
                    rows[name] = []  # a missing grant or table reads as no data, not as zero
        free = self.disk.free_mib() if self.disk is not None else None
        floor = self.disk.min_free_mib if self.disk is not None else 0
        return prometheus_text(
            snapshot, reserved, apps,
            evaluate(snapshot, reserved_mib=reserved, apps=apps,
                     incidents=self._incident_counts(None)),
        ) + operational_text(rows, free, floor)  # fmt: skip

    # --- orchestration (E6, ADR-0028): actions 81-83, 85, 86, 89, 90; read only ----------------

    def orchestrator(self, request: Request, ctx: TrustedContext) -> Response:
        part = request.path_params.get("part", "status")
        view = self.orchestration
        if view is None or part not in ORCHESTRATOR_VIEWS:
            return _error("not_found", 404)
        return _json(getattr(view, part)())

    def orchestrator_item(self, request: Request, ctx: TrustedContext) -> Response:
        part, name = request.path_params["part"], request.path_params["name"]
        view = self.orchestration
        found = (
            view.worker(name) if view is not None and part == "workers"
            else view.container(name) if view is not None and part == "containers" else None
        )  # fmt: skip
        return _error("not_found", 404) if found is None else _json(found)

    # --- registry: see, and revoke (R31) ---------------------------------------------------------

    def registry(self, request: Request, ctx: TrustedContext) -> Response:
        """People, devices and grants of the operator's tenant: metadata only."""
        with self.engine.connect() as db:
            people = db.execute(text(
                "SELECT u.id, u.kind, u.active, "
                "coalesce(string_agg(r.role, ',' ORDER BY r.role), '') AS roles "
                "FROM pel.users u LEFT JOIN pel.user_roles r ON r.user_id = u.id "
                "WHERE u.tenant_id = :t GROUP BY u.id ORDER BY u.id LIMIT 200"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
            devices = db.execute(text(
                "SELECT client_id, kind, enrolled, recipient_profile, revoked_at FROM pel.clients "
                "WHERE tenant_id = :t ORDER BY client_id LIMIT 200"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
            grants = db.execute(text(
                "SELECT g.id, g.user_id, g.client_id, g.purpose, g.issued_at, g.expires_at, "
                "g.revoked_at, (g.revoked_at IS NULL AND g.expires_at > now()) AS live "
                "FROM pel.grants g JOIN pel.users u ON u.id = g.user_id "
                "WHERE u.tenant_id = :t ORDER BY g.issued_at DESC LIMIT 200"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
            requests = db.execute(text(
                "SELECT id, user_id, purpose, minutes, reason, requested_at, expires_at, status, "
                "decided_by, grant_id, (status = 'pending' AND expires_at <= now()) AS lapsed "
                "FROM pel.access_requests WHERE tenant_id = :t ORDER BY requested_at DESC "
                "LIMIT 100"
            ), {"t": ctx.tenant_id}).all()  # fmt: skip
        return _json({
            # Read only: the owner decides each request with pelctl (F1, ADR-0033).
            "access_requests": [{"request_id": a.id, "user_id": a.user_id,
                                 "purpose": a.purpose, "minutes": a.minutes,
                                 "reason": a.reason, "requested_at": _iso(a.requested_at),
                                 "expires_at": _iso(a.expires_at),
                                 "status": "expired" if a.lapsed else a.status,
                                 "decided_by": a.decided_by, "grant_id": a.grant_id}
                                for a in requests],
            "people": [{"user_id": p.id, "kind": p.kind, "active": p.active,
                        "roles": [r for r in p.roles.split(",") if r]} for p in people],
            "devices": [{"client_id": d.client_id, "kind": d.kind, "enrolled": d.enrolled,
                         "recipient_profile": d.recipient_profile,
                         "revoked_at": _iso(d.revoked_at), "yours": d.client_id == ctx.client_id}
                        for d in devices],
            "grants": [{"grant_id": g.id, "user_id": g.user_id, "client_id": g.client_id,
                        "purpose": g.purpose, "issued_at": _iso(g.issued_at),
                        "expires_at": _iso(g.expires_at), "revoked_at": _iso(g.revoked_at),
                        "live": bool(g.live)} for g in grants],
        })  # fmt: skip

    def revoke_grant(self, request: Request, ctx: TrustedContext) -> Response:
        """Revoke a grant of this tenant now. Like ``pelctl revoke-grant``, it waits for releases
        in flight under the grant (their advisory lock) and blocks new ones."""
        grant_id = request.path_params["grant_id"]
        with self.engine.begin() as db:
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:g, 2))"),
                       {"g": grant_id})  # fmt: skip
            changed = db.execute(text(
                "UPDATE pel.grants g SET revoked_at = now() FROM pel.users u "
                "WHERE g.id = :g AND u.id = g.user_id AND u.tenant_id = :t "
                "AND g.revoked_at IS NULL"
            ), {"g": grant_id, "t": ctx.tenant_id}).rowcount  # fmt: skip
        if not changed:  # another tenant's, unknown or already revoked: indistinguishable
            self._record(ctx, "console_revoke", "denied", ReasonCode.EXPLICIT_DENY)
            return _error("not_found", 404)
        self._record(ctx, "console_revoke", "allowed")
        return _json({"grant_id": grant_id, "revoked": True})

    def revoke_device(self, request: Request, ctx: TrustedContext) -> Response:
        """Revoke a device or agent client of this tenant now: its tokens stop working at the
        next request. Never the client this operator is signed in with (no self lock-out)."""
        client_id = request.path_params["client_id"]
        if client_id == ctx.client_id:
            self._record(ctx, "console_revoke", "denied", ReasonCode.EXPLICIT_DENY)
            return _error("own_client", 409)
        with self.engine.begin() as db:
            changed = db.execute(text(
                "UPDATE pel.clients SET revoked_at = now() WHERE client_id = :c "
                "AND tenant_id = :t AND revoked_at IS NULL"
            ), {"c": client_id, "t": ctx.tenant_id}).rowcount  # fmt: skip
        if not changed:
            self._record(ctx, "console_revoke", "denied", ReasonCode.EXPLICIT_DENY)
            return _error("not_found", 404)
        self._record(ctx, "console_revoke", "allowed")
        return _json({"client_id": client_id, "revoked": True})

    # --- the page --------------------------------------------------------------------------------

    async def index(self, request: Request) -> Response:
        page = self.static_dir / "index.html" if self.static_dir else None
        if page is None or not page.is_file():
            return Response("console UI not built: run make console-build\n",
                            media_type="text/plain", headers=SECURITY_HEADERS)  # fmt: skip
        return FileResponse(page, headers=SECURITY_HEADERS)

    def app(self, allowed_hosts: list[str]) -> Starlette:
        g = self.guarded
        routes: list[BaseRoute] = [
            Route("/", self.index),
            Route("/auth/login", self.signin.login),
            Route("/auth/callback", self.signin.callback),
            Route("/auth/logout", self.signin.logout, methods=["POST"]),
            Route("/api/v1/session", self.session),
            Route("/api/v1/status", g("console_status")(self.status)),
            Route("/api/v1/jobs", g("console_jobs")(self.jobs)),
            Route("/api/v1/lineage/{node_id:str}", g("console_jobs")(self.lineage)),
            Route("/api/v1/approvals", g("console_approvals")(self.approvals)),
            Route("/api/v1/approvals/{approval_id:str}/decision",
                  g("console_decide", writes=True)(self.decide), methods=["POST"]),
            Route("/api/v1/audit", g("console_audit")(self.audit_view)),
            Route("/api/v1/policy/simulate", g("console_simulate", writes=True)(self.simulate),
                  methods=["POST"]),
            Route("/api/v1/registry", g("console_registry")(self.registry)),
            Route("/api/v1/system", g("console_system")(self.system)),
            Route("/api/v1/alerts", g("console_alerts")(self.alerts_view)),
            Route("/api/v1/incidents", g("console_alerts")(self.incidents_view)),
            Route("/api/v1/catalog", g("console_status")(self.catalog_view)),
            Route("/metrics", self.metrics),
            Route("/api/v1/commands", g("console_system")(self.commands)),
            Route("/api/v1/commands/{action:str}",
                  g("console_operate", writes=True)(self.request_command), methods=["POST"]),
            Route("/api/v1/commands/{action:str}/{app_id:str}",
                  g("console_operate", writes=True)(self.request_command), methods=["POST"]),
            Route("/api/v1/commands/{action:str}/{app_id:str}/{amount:int}",
                  g("console_operate", writes=True)(self.request_command), methods=["POST"]),
            Route("/api/v1/orchestrator", g("console_system")(self.orchestrator)),
            Route("/api/v1/orchestrator/{part:str}", g("console_system")(self.orchestrator)),
            Route("/api/v1/orchestrator/{part:str}/{name:str}",
                  g("console_system")(self.orchestrator_item)),
            Route("/api/v1/grants/{grant_id:str}/revoke",
                  g("console_revoke", writes=True)(self.revoke_grant), methods=["POST"]),
            Route("/api/v1/devices/{client_id:str}/revoke",
                  g("console_revoke", writes=True)(self.revoke_device), methods=["POST"]),
        ]  # fmt: skip
        if self.static_dir is not None and (self.static_dir / "assets").is_dir():
            routes.append(Mount("/assets", StaticFiles(directory=self.static_dir / "assets")))
        hosts = Middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
        return Starlette(routes=routes, middleware=[Middleware(FailClosed), hosts])
