"""``pelctl``: operator commands. Run by a person on the Spark, never by the gateway.

Every command that changes state uses the ``pel_migrator`` role (the owner of the schema), which the
gateway never holds. Nothing here prints a password, a token or a private key.
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, text

from pel_core.audit import verify_chain
from pel_core.audit.postgres import read_chain
from pel_core.clock import utc_now
from pel_core.db.engine import make_engine
from pel_core.receipts import SignedReceipt, generate_key_file, load_public_key, verify_receipt
from pel_core.secrets import check_owner_only
from pel_core.settings import Settings
from pel_core.synthetic import CANARY_MARK, TENANT_A, TENANT_B, generate

DEV_IDENTITIES = "dev-identities.json"


def _migrator(settings: Settings) -> Engine:
    return make_engine(settings, "migrator", pool_size=1)


def cmd_generate_receipt_key(settings: Settings, _: argparse.Namespace) -> int:
    path = settings.receipt_key_file
    if path.exists():
        print(f"refusing: {path} already exists; keys are never overwritten", file=sys.stderr)
        return 1
    key_id = generate_key_file(path)
    print(f"created receipt signing key {key_id} at {path} (mode 600); public key beside it")
    return 0


def cmd_load_synthetic(settings: Settings, _: argparse.Namespace) -> int:
    """Replace the finance table with the synthetic dataset. Refuses if any row is not synthetic."""
    dataset = generate()
    engine = _migrator(settings)
    with engine.begin() as db:
        foreign = db.execute(
            text("SELECT count(*) FROM finance.employees WHERE employee_id NOT LIKE :mark"),
            {"mark": f"{CANARY_MARK}-%"},
        ).scalar_one()
        if foreign:
            print("refusing: the finance table holds rows that are not synthetic", file=sys.stderr)
            return 1
        db.execute(text("DELETE FROM finance.employees"))
        db.execute(
            text(
                "INSERT INTO finance.employees (row_key, tenant_id, employee_id, full_name, "
                "department, salary_usd, hire_year) VALUES (:k, :t, :e, :n, :d, :s, :h)"
            ),
            [
                {
                    "k": secrets.token_hex(16),
                    "t": e.tenant_id,
                    "e": e.employee_id,
                    "n": e.full_name,
                    "d": e.department,
                    "s": e.salary_usd,
                    "h": e.hire_year,
                }
                for e in dataset.employees
            ],
        )
    engine.dispose()
    print(f"loaded {len(dataset.employees)} synthetic records (digest {dataset.digest()[:16]})")
    return 0


TEST_APP_SCOPES = ("jobs:read", "private_files:read", "self_service:read")
"""The synthetic application's seeded ceiling: reading only (tests widen and narrow it)."""


def seed_registry(engine: Engine, identities: dict[str, Any], *, grant_minutes: int = 60) -> None:
    """Insert the synthetic tenants, users, roles, clients, agent and grants. Idempotent."""
    issuer = identities["issuer"]
    subjects = identities["subjects"]
    agent_subject = identities["clients"]["pel-agent-ext-1"]["subject"]
    users = [
        ("user-analyst-a", TENANT_A, subjects["analyst-a"], "human", ["financial_analyst"]),
        ("user-analyst-b", TENANT_B, subjects["analyst-b"], "human", ["financial_analyst"]),
        ("user-employee-a", TENANT_A, subjects["employee-a"], "human", ["employee"]),
        ("user-hr-admin-a", TENANT_A, subjects["hr-admin-a"], "human", ["hr_admin"]),
        ("svc-agent-ext-1", TENANT_A, agent_subject, "service", ["external_agent"]),
        # P8: an operator has console authority only; no data role.
        ("user-operator-a", TENANT_A, subjects["operator-a"], "human", ["pel_operator"]),
    ]
    safe, viewer = "external_safe", "managed_viewer"
    clients = [
        ("pel-test-runner", TENANT_A, "device", "device-test-runner", True, safe),
        ("pel-test-runner-b", TENANT_B, "device", "device-test-runner-b", True, safe),
        ("pel-device-mac-1", TENANT_A, "device", "device-mac-1", True, safe),
        ("pel-unenrolled", TENANT_A, "device", "device-unenrolled", False, safe),
        ("pel-agent-ext-1", TENANT_A, "agent", "agent-host-ext-1", True, safe),
        # P8: browsers on the Spark itself; the viewer shows content to a person, never a model.
        ("pel-console", TENANT_A, "device", "device-spark-console", True, safe),
        ("pel-console-test", TENANT_A, "device", "device-spark-console-test", True, safe),
        ("pel-viewer", TENANT_A, "device", "device-spark-viewer", True, viewer),
        ("pel-viewer-test", TENANT_A, "device", "device-spark-viewer-test", True, viewer),
        # W1 (ADR-0035): the workspace answers to a person under the same policies as an MCP host.
        ("pel-workspace", TENANT_A, "device", "device-spark-workspace", True, safe),
        ("pel-workspace-test", TENANT_A, "device", "device-spark-workspace-test", True, safe),
        # AP1 (ADR-0045): a synthetic application for tests; its scopes are seeded below.
        ("pel-app-test", TENANT_A, "application", "app-test", True, safe),
    ]
    now = utc_now()
    with engine.begin() as db:
        for tenant in (TENANT_A, TENANT_B):
            db.execute(
                text("INSERT INTO pel.tenants (id) VALUES (:id) ON CONFLICT DO NOTHING"),
                {"id": tenant},
            )
        for user_id, tenant, subject, kind, roles in users:
            db.execute(
                text(
                    "INSERT INTO pel.users (id, tenant_id, issuer, subject, kind) "
                    "VALUES (:id, :t, :iss, :sub, :kind) ON CONFLICT (id) DO UPDATE "
                    "SET issuer = excluded.issuer, subject = excluded.subject"
                ),
                {"id": user_id, "t": tenant, "iss": issuer, "sub": subject, "kind": kind},
            )
            for role in roles:
                db.execute(
                    text(
                        "INSERT INTO pel.user_roles (user_id, role) VALUES (:u, :r) "
                        "ON CONFLICT DO NOTHING"
                    ),
                    {"u": user_id, "r": role},
                )
        for client_id, tenant, kind, device, enrolled, profile in clients:
            db.execute(
                text(
                    "INSERT INTO pel.clients (client_id, tenant_id, kind, device_id, enrolled, "
                    "recipient_profile) VALUES (:c, :t, :k, :d, :e, :p) "
                    "ON CONFLICT (client_id) DO NOTHING"
                ),
                {"c": client_id, "t": tenant, "k": kind, "d": device, "e": enrolled, "p": profile},
            )
        for scope in TEST_APP_SCOPES:
            db.execute(
                text("INSERT INTO pel.application_scopes (client_id, scope) VALUES "
                     "('pel-app-test', :s) ON CONFLICT DO NOTHING"), {"s": scope},
            )  # fmt: skip
        db.execute(
            text(
                "INSERT INTO pel.agents (client_id, agent_id, service_user_id, sponsor_user_id) "
                "VALUES ('pel-agent-ext-1', 'agent-ext-1', 'svc-agent-ext-1', 'user-employee-a') "
                "ON CONFLICT DO NOTHING"
            )
        )
        for user_id in ("user-analyst-a", "user-analyst-b"):
            active = db.execute(
                text(
                    "SELECT count(*) FROM pel.grants WHERE user_id = :u AND revoked_at IS NULL "
                    "AND expires_at > :now"
                ),
                {"u": user_id, "now": now},
            ).scalar_one()
            if not active:
                db.execute(
                    text(
                        "INSERT INTO pel.grants (id, user_id, purpose, issued_at, expires_at, "
                        "approved_by) VALUES (:id, :u, 'financial_reporting', :now, :until, "
                        "'pelctl:synthetic-seed')"
                    ),
                    {
                        "id": f"grant-{secrets.token_hex(8)}",
                        "u": user_id,
                        "now": now,
                        "until": now + timedelta(minutes=grant_minutes),
                    },
                )


def cmd_seed_dev_registry(settings: Settings, args: argparse.Namespace) -> int:
    identity_file = settings.secrets_dir / DEV_IDENTITIES
    check_owner_only(identity_file)
    identities = json.loads(identity_file.read_text())
    if identities["issuer"].rstrip("/") != str(settings.issuer_url).rstrip("/"):
        print("refusing: identities were created for a different issuer", file=sys.stderr)
        return 1
    engine = _migrator(settings)
    seed_registry(engine, identities, grant_minutes=args.grant_minutes)
    engine.dispose()
    print("synthetic registry seeded (2 tenants, 6 users, 12 clients, 1 agent, analyst grants)")
    return 0


def revoke_grant(engine: Engine, grant_id: str) -> bool:
    """Revoke a grant. Waits for in-flight releases under it, and blocks new ones, via the grant's
    advisory lock (releases hold it shared)."""
    with engine.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:g, 2))"), {"g": grant_id})
        changed = db.execute(
            text("UPDATE pel.grants SET revoked_at = :now WHERE id = :g AND revoked_at IS NULL"),
            {"g": grant_id, "now": utc_now()},
        ).rowcount
    return bool(changed)


MAX_GRANT_MINUTES = 24 * 60
_PURPOSE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def issue_grant(engine: Engine, user_id: str, purpose: str, minutes: int, approved_by: str) -> str:
    """Issue a time-limited grant for an active person (owner decision R31: grants are issued
    by the owner with ``pelctl`` only, never from the console). Returns the grant id."""
    if not _PURPOSE.fullmatch(purpose):
        raise ValueError("purpose must be a lower-case name such as financial_reporting")
    if not 1 <= minutes <= MAX_GRANT_MINUTES:
        raise ValueError(f"minutes must be between 1 and {MAX_GRANT_MINUTES}")
    if not approved_by.strip() or len(approved_by) > 64:
        raise ValueError("--by names the person issuing the grant")
    with engine.begin() as db:
        return _insert_grant(db, user_id, purpose, minutes, approved_by)


def _insert_grant(db: Any, user_id: str, purpose: str, minutes: int, approved_by: str) -> str:
    now = utc_now()
    grant_id = f"grant-{secrets.token_hex(8)}"
    person = db.execute(
        text("SELECT kind, active FROM pel.users WHERE id = :u"), {"u": user_id}
    ).first()
    if person is None or not person.active or person.kind != "human":
        raise ValueError("no active person with that id")
    db.execute(
        text(
            "INSERT INTO pel.grants (id, user_id, purpose, issued_at, expires_at, approved_by) "
            "VALUES (:id, :u, :p, :now, :until, :by)"
        ),
        {"id": grant_id, "u": user_id, "p": purpose, "now": now,
         "until": now + timedelta(minutes=minutes), "by": f"pelctl:{approved_by.strip()}"},
    )  # fmt: skip
    return grant_id


_REQUESTS = (
    "SELECT id, user_id, tenant_id, purpose, minutes, reason, requested_at, expires_at, status, "
    "decided_by, grant_id FROM pel.access_requests "
)
_PENDING_REQUESTS = text(
    _REQUESTS + "WHERE status = 'pending' AND expires_at > now() ORDER BY requested_at LIMIT 200"
)
_ALL_REQUESTS = text(_REQUESTS + "ORDER BY requested_at LIMIT 200")


def list_access_requests(engine: Engine, *, everything: bool = False) -> list[Any]:
    """Pending access requests (all of them with ``everything``), oldest first."""
    with engine.connect() as db:
        return list(db.execute(_ALL_REQUESTS if everything else _PENDING_REQUESTS).all())


def decide_access_request(
    engine: Engine, request_id: str, approve: bool, by: str, minutes: int | None = None
) -> str | None:
    """Approve (issuing the grant in the same transaction) or deny one pending request.
    Returns the grant id when approved, None when denied. Raises ValueError if it cannot."""
    if not by.strip() or len(by) > 64:
        raise ValueError("--by names the person deciding")
    with engine.begin() as db:
        row = db.execute(text(
            "SELECT user_id, purpose, minutes, status, expires_at > now() AS live "
            "FROM pel.access_requests WHERE id = :id FOR UPDATE"
        ), {"id": request_id}).first()  # fmt: skip
        if row is None or row.status != "pending" or not row.live:
            raise ValueError("no pending access request with that id")
        grant_id = None
        if approve:
            chosen = row.minutes if minutes is None else minutes
            if not 1 <= chosen <= MAX_GRANT_MINUTES:
                raise ValueError(f"minutes must be between 1 and {MAX_GRANT_MINUTES}")
            if not _PURPOSE.fullmatch(row.purpose):
                raise ValueError("the request names an invalid purpose")
            grant_id = _insert_grant(db, row.user_id, row.purpose, chosen, by)
        db.execute(text(
            "UPDATE pel.access_requests SET status = :s, decided_at = now(), decided_by = :by, "
            "grant_id = :g WHERE id = :id"
        ), {"s": "approved" if approve else "denied", "by": f"pelctl:{by.strip()}",
            "g": grant_id, "id": request_id})  # fmt: skip
    return grant_id


def cmd_emergency(settings: Settings, args: argparse.Namespace) -> int:
    """``emergency-stop``, ``resume`` and ``emergency-status`` (F1, ADR-0033)."""
    from pel_core import emergency

    engine = _migrator(settings)
    try:
        if args.command == "emergency-stop":
            command = emergency.request_stop(engine, args.by)
            print(
                "emergency stop set: nothing new starts; the gateway cancels every job and "
                f"stops MCP-PEL's model applications ({command}). Lift it with pelctl resume."
            )
        elif args.command == "resume":
            print("lifted" if emergency.lift(engine, args.by) else "no emergency stop in force")
        else:
            state = emergency.status(engine)
            print(f"active since {state.since:%Y-%m-%d %H:%M:%S}Z by {state.set_by}"
                  if state.active and state.since else "not active")  # fmt: skip
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    return 0


def cmd_access_requests(settings: Settings, args: argparse.Namespace) -> int:
    engine = _migrator(settings)
    rows = list_access_requests(engine, everything=args.all)
    engine.dispose()
    if not rows:
        print("no pending access requests" if not args.all else "no access requests")
    for r in rows:
        print(f"{r.id}  {r.user_id} ({r.tenant_id})  {r.purpose} for {r.minutes} min  "
              f"{r.status}  requested {r.requested_at:%Y-%m-%d %H:%M}Z")  # fmt: skip
        print(f"    reason: {r.reason}")
    return 0


def cmd_decide_access(settings: Settings, args: argparse.Namespace) -> int:
    engine = _migrator(settings)
    try:
        grant = decide_access_request(
            engine, args.request_id, args.approve, args.by, getattr(args, "minutes", None)
        )
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print(f"approved: issued {grant}" if grant else "denied")
    return 0


def cmd_issue_grant(settings: Settings, args: argparse.Namespace) -> int:
    engine = _migrator(settings)
    try:
        grant_id = issue_grant(engine, args.user_id, args.purpose, args.minutes, args.by)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print(f"issued {grant_id} for {args.user_id} ({args.purpose}, {args.minutes} minutes)")
    return 0


def cmd_revoke_grant(settings: Settings, args: argparse.Namespace) -> int:
    engine = _migrator(settings)
    changed = revoke_grant(engine, args.grant_id)
    engine.dispose()
    print("revoked" if changed else "no active grant with that id")
    return 0 if changed else 1


def cmd_verify_receipt(settings: Settings, args: argparse.Namespace) -> int:
    engine = make_engine(settings, "app", pool_size=1)
    with engine.connect() as db:
        row = db.execute(
            text(
                "SELECT receipt_id, key_id, body_canonical, signature FROM pel.release_receipts "
                "WHERE receipt_id = :r"
            ),
            {"r": args.receipt_id},
        ).first()
    engine.dispose()
    if row is None:
        print("no such receipt", file=sys.stderr)
        return 1
    public_path = Path(args.public_key or settings.receipt_key_file.with_suffix(".pub.pem"))
    public = load_public_key(public_path)
    from pel_core.receipts import key_id_for

    result = verify_receipt(SignedReceipt(*row), {key_id_for(public): public})
    print("receipt verifies" if result.ok else f"receipt FAILS: {result.problem}")
    return 0 if result.ok else 1


def decide_approval(engine: Engine, approval_id: str, decision: str, by: str) -> bool:
    """An operator's decision on a pending, unexpired approval request (P6.3)."""
    with engine.begin() as db:
        changed = db.execute(
            text(
                "UPDATE pel.approvals SET decision = :decision, decided_by = :by, "
                "decided_at = now() WHERE id = :id AND decision IS NULL AND expires_at > now()"
            ),
            {"decision": decision, "by": by, "id": approval_id},
        ).rowcount
    return bool(changed)


def cmd_approvals(settings: Settings, _: argparse.Namespace) -> int:
    engine = _migrator(settings)
    with engine.connect() as db:
        rows = db.execute(
            text(
                "SELECT id, tenant_id, user_id, scope, expires_at FROM pel.approvals "
                "WHERE decision IS NULL AND expires_at > now() ORDER BY requested_at"
            )
        ).all()
    engine.dispose()
    for row in rows:
        until = f"{row.expires_at:%Y-%m-%d %H:%M}Z"
        print(f"{row.id}  {row.tenant_id}/{row.user_id}  {json.dumps(row.scope)}  until {until}")
    print(f"{len(rows)} pending")
    return 0


def cmd_decide(settings: Settings, args: argparse.Namespace) -> int:
    if not re.fullmatch(r"apr-[0-9a-f]{32}", args.approval_id) or not re.fullmatch(
        r"[a-z][a-z0-9_.-]{0,63}", args.by
    ):
        print("refusing: malformed approval id or operator name", file=sys.stderr)
        return 2
    engine = _migrator(settings)
    done = decide_approval(engine, args.approval_id, args.decision, args.by)
    engine.dispose()
    print(f"{args.decision}: {args.approval_id}" if done else "no pending request with that id")
    return 0 if done else 1


ASSIGNABLE_ROLES = ("developer",)
"""Roles the owner adds or removes with ``pelctl`` (E3, ADR-0023). The others are seeded; the
operator role never joins a data role."""


def set_role(engine: Engine, user_id: str, role: str, *, add: bool) -> bool:
    """Add or remove an assignable role for an active person. True if anything changed."""
    if role not in ASSIGNABLE_ROLES:
        raise ValueError(f"only these roles are managed here: {', '.join(ASSIGNABLE_ROLES)}")
    with engine.begin() as db:
        person = db.execute(
            text("SELECT kind, active FROM pel.users WHERE id = :u"), {"u": user_id}
        ).first()
        if person is None or not person.active or person.kind != "human":
            raise ValueError("no active person with that id")
        held = set(
            db.execute(
                text("SELECT role FROM pel.user_roles WHERE user_id = :u"), {"u": user_id}
            ).scalars()
        )
        if add and "pel_operator" in held:
            raise ValueError("an operator holds console authority only, never a data role")
        statement = (
            "INSERT INTO pel.user_roles (user_id, role) VALUES (:u, :r) ON CONFLICT DO NOTHING"
            if add
            else "DELETE FROM pel.user_roles WHERE user_id = :u AND role = :r"
        )
        return bool(db.execute(text(statement), {"u": user_id, "r": role}).rowcount)


def cmd_role(settings: Settings, args: argparse.Namespace) -> int:
    engine = _migrator(settings)
    try:
        changed = set_role(engine, args.user_id, args.role, add=args.add)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    verb = "added" if args.add else "removed"
    print(f"{verb} {args.role} for {args.user_id}" if changed else "nothing to change")
    return 0


def cmd_apps(settings: Settings, args: argparse.Namespace) -> int:
    """Owner-registered applications (ADR-0045): register, change scopes, list, revoke."""
    from pel_core.applications import list_apps, register_app, revoke_app, set_app_scopes

    engine = _migrator(settings)
    try:
        if args.command == "add-app":
            register_app(engine, args.client_id, args.tenant, args.scope)
            print(f"registered {args.client_id} with {len(set(args.scope))} scopes; create its "
                  "Keycloak client with: uv run python tools/keycloak_setup.py app "
                  f"{args.client_id} --redirect <address>")  # fmt: skip
        elif args.command == "set-app-scopes":
            allowed = set_app_scopes(engine, args.client_id, args.scope)
            print(f"{args.client_id}: {', '.join(allowed) or 'no scopes (it can use nothing)'}")
        elif args.command == "revoke-app":
            done = revoke_app(engine, args.client_id)
            print(f"revoked {args.client_id}" if done else "no live application with that id")
            return 0 if done else 1
        else:
            for app in list_apps(engine):
                state = "revoked" if app.revoked_at else "live"
                print(f"{app.client_id}  {app.tenant_id}  {state}  {' '.join(app.scopes) or '-'}")
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    return 0


def change_for_review(engine: Engine, artifact_dir: Path, change_id: str) -> tuple[Any, bytes]:
    """A proposed change and its exact diff, checked against the recorded SHA-256 (ADR-0023)."""
    import hashlib

    with engine.connect() as db:
        row = db.execute(
            text(
                "SELECT c.id, c.tenant_id, c.user_id, c.repository, c.base_commit, c.diff_sha256, "
                "c.files, c.added, c.removed, c.label, c.status, c.branch, c.commit_sha, "
                "c.expires_at, a.storage_name FROM pel.code_changes c "
                "JOIN pel.artifacts a ON a.id = c.artifact_id WHERE c.id = :id"
            ),
            {"id": change_id},
        ).first()
    if row is None:
        raise ValueError("no change with that id")
    if not re.fullmatch(r"[0-9a-f]{48}", row.storage_name):
        raise ValueError("unexpected artifact name")
    try:
        data = (artifact_dir / row.storage_name).read_bytes()
    except FileNotFoundError:
        raise ValueError("the diff is no longer stored (expired or deleted)") from None
    if hashlib.sha256(data).hexdigest() != row.diff_sha256:
        raise ValueError("the stored diff does not match its recorded digest")
    return row, data


def cmd_show_change(settings: Settings, args: argparse.Namespace) -> int:
    if not re.fullmatch(r"chg-[0-9a-f]{32}", args.change_id):
        print("refusing: malformed change id", file=sys.stderr)
        return 2
    engine = _migrator(settings)
    try:
        row, diff = change_for_review(engine, settings.artifact_dir, args.change_id)
    except ValueError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(f"change      {row.id} ({row.status}, label {row.label})")
    print(f"requested   {row.tenant_id}/{row.user_id}")
    print(f"repository  {row.repository} at {row.base_commit}")
    print(f"diff        {row.files} files, +{row.added} -{row.removed}, sha256 {row.diff_sha256}")
    if row.commit_sha:
        print(f"applied     {row.branch} = {row.commit_sha}")
    print(f"expires     {row.expires_at:%Y-%m-%d %H:%M}Z")
    print("-" * 72)
    sys.stdout.write(diff.decode(errors="replace"))
    return 0


def cmd_verify_audit(settings: Settings, _: argparse.Namespace) -> int:
    engine = make_engine(settings, "app", pool_size=1)
    check = verify_chain(read_chain(engine))
    engine.dispose()
    if check.ok:
        print(f"audit chain intact: {check.rows} records, head {check.head[:16]}")
        return 0
    print(f"audit chain BROKEN at record {check.first_bad_seq}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pelctl", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("generate-receipt-key", help="create the owner-only receipt signing key")
    commands.add_parser("load-synthetic", help="load the synthetic finance dataset")
    seed = commands.add_parser("seed-dev-registry", help="register synthetic users and clients")
    seed.add_argument("--grant-minutes", type=int, default=60)
    issue = commands.add_parser("issue-grant", help="issue a time-limited grant to a person")
    issue.add_argument("user_id")
    issue.add_argument("--purpose", required=True)
    issue.add_argument("--minutes", type=int, required=True)
    issue.add_argument("--by", required=True, help="who is issuing it (recorded)")
    revoke = commands.add_parser("revoke-grant", help="revoke a grant now")
    revoke.add_argument("grant_id")
    verify = commands.add_parser("verify-receipt", help="verify a stored receipt's signature")
    verify.add_argument("receipt_id")
    verify.add_argument("--public-key")
    commands.add_parser("verify-audit", help="verify the audit hash chain")
    commands.add_parser("approvals", help="list pending approval requests")
    for decision, verb in (("approved", "approve"), ("denied", "deny")):
        decide = commands.add_parser(verb, help=f"{verb} a pending approval request")
        decide.add_argument("approval_id")
        decide.add_argument("--by", required=True, help="the deciding operator's name")
        decide.set_defaults(decision=decision)
    for verb, add in (("add-role", True), ("remove-role", False)):
        role = commands.add_parser(verb, help=f"{verb.split('-')[0]} a person's developer role")
        role.add_argument("user_id")
        role.add_argument("role", choices=ASSIGNABLE_ROLES)
        role.set_defaults(add=add)
    stop = commands.add_parser("emergency-stop", help="stop all MCP-PEL work now")
    stop.add_argument("--by", required=True, help="who is stopping it (recorded)")
    lift = commands.add_parser("resume", help="lift the emergency stop")
    lift.add_argument("--by", required=True, help="who is lifting it (recorded)")
    commands.add_parser("emergency-status", help="whether an emergency stop is in force")
    listing = commands.add_parser("access-requests", help="list pending access requests")
    listing.add_argument("--all", action="store_true", help="include decided and lapsed ones")
    grant_it = commands.add_parser("approve-access-request",
                                   help="approve a request: issues its grant")  # fmt: skip
    grant_it.add_argument("request_id")
    grant_it.add_argument("--by", required=True, help="who is approving it (recorded)")
    grant_it.add_argument("--minutes", type=int, help="shorter or longer than requested")
    grant_it.set_defaults(approve=True)
    refuse = commands.add_parser("deny-access-request", help="deny an access request")
    refuse.add_argument("request_id")
    refuse.add_argument("--by", required=True, help="who is denying it (recorded)")
    refuse.set_defaults(approve=False)
    show = commands.add_parser("show-change", help="show a coder change and its exact diff")
    show.add_argument("change_id")
    add_app = commands.add_parser("add-app", help="register an application and its scopes")
    add_app.add_argument("client_id", help="pel-app-<name>, also its Keycloak client id")
    add_app.add_argument("--tenant", required=True)
    add_app.add_argument("--scope", action="append", default=[],
                         help="<group>:read or <group>:write; repeat for each")  # fmt: skip
    scopes = commands.add_parser("set-app-scopes", help="replace an application's scopes")
    scopes.add_argument("client_id")
    scopes.add_argument("--scope", action="append", default=[])
    commands.add_parser("list-apps", help="list applications and their scopes")
    revoke_app = commands.add_parser("revoke-app", help="revoke an application now (final)")
    revoke_app.add_argument("client_id")
    args = parser.parse_args(argv)
    handlers = {
        "add-app": cmd_apps,
        "set-app-scopes": cmd_apps,
        "list-apps": cmd_apps,
        "revoke-app": cmd_apps,
        "add-role": cmd_role,
        "remove-role": cmd_role,
        "show-change": cmd_show_change,
        "access-requests": cmd_access_requests,
        "emergency-stop": cmd_emergency,
        "resume": cmd_emergency,
        "emergency-status": cmd_emergency,
        "approve-access-request": cmd_decide_access,
        "deny-access-request": cmd_decide_access,
        "generate-receipt-key": cmd_generate_receipt_key,
        "load-synthetic": cmd_load_synthetic,
        "seed-dev-registry": cmd_seed_dev_registry,
        "issue-grant": cmd_issue_grant,
        "revoke-grant": cmd_revoke_grant,
        "verify-receipt": cmd_verify_receipt,
        "verify-audit": cmd_verify_audit,
        "approvals": cmd_approvals,
        "approve": cmd_decide,
        "deny": cmd_decide,
    }
    return handlers[args.command](Settings.from_operator_file(), args)


if __name__ == "__main__":
    sys.exit(main())
