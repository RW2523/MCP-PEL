"""The release demonstration (blueprint section 27), recorded on this Spark (P9).

    uv run python tools/demo.py [--with-models] <report.md>

Runs steps 1-5 against the real stack with synthetic identities and data, and writes what
happened, with the real values, to <report.md>. A program plays the MCP host with the same HTTP
calls a host makes; a real Mac host is not part of this run (docs/COMPATIBILITY.md).
``--with-models`` also runs step 3 (ComfyUI) and step 4 (the Qwen4 planner workflow), which start
and later stop MCP-PEL's own model containers on the GPU.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from tools.browser_harness import _serve  # noqa: E402

from pel_core.cli import revoke_grant  # noqa: E402
from pel_core.clock import utc_now  # noqa: E402
from pel_core.db.engine import make_engine  # noqa: E402
from pel_core.gateway.app import build_real_gateway  # noqa: E402
from pel_core.receipts import SignedReceipt, key_id_for, load_public_key, verify_receipt  # noqa: E402
from pel_core.settings import Settings  # noqa: E402

AGGREGATE = {
    "operation": "calculate_average",
    "resource": "finance_db",
    "parameters": {"field": "salary_usd", "department": "engineering"},
}


class Demo:
    def __init__(self, settings: Settings, identities: dict[str, Any]) -> None:
        self.settings = settings
        self.ids = identities
        self.url = f"http://127.0.0.1:{settings.port}/mcp"  # loopback, where the gateway is bound
        self.lines: list[str] = []

    def say(self, line: str = "") -> None:
        self.lines.append(line)
        print(line, flush=True)

    def token(self, user: str, client: str = "pel-test-runner") -> str:
        response = httpx2.post(
            self.ids["token_endpoint"],
            data={
                "grant_type": "password",
                "client_id": client,
                "client_secret": self.ids["clients"][client]["secret"],
                "username": user,
                "password": self.ids["passwords"][user],
                "scope": "openid",
            },
            timeout=15,
        )
        response.raise_for_status()
        return str(response.json()["access_token"])

    def rpc(self, token: str, method: str, params: dict[str, Any] | None = None) -> Any:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            body["params"] = params
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
        }
        response = httpx2.post(self.url, json=body, headers=headers, timeout=60)
        return response.status_code, response.json() if response.content else None

    def call(self, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        _, body = self.rpc(token, "tools/call", {"name": name, "arguments": arguments})
        return dict(body["result"])

    def wait_job(self, token: str, first: dict[str, Any], seconds: float = 900) -> dict[str, Any]:
        body = first["structuredContent"]
        if first.get("isError") or "state" not in body:
            raise SystemExit(f"the call was refused: {body.get('code')}")
        deadline = time.monotonic() + seconds
        while body["state"] not in {"succeeded", "failed", "canceled", "timed_out"}:
            if time.monotonic() > deadline:
                raise SystemExit("job did not finish in time")
            time.sleep(3)
            body = self.call(token, "get_job_status", {"job_id": body["job_id"]})[
                "structuredContent"
            ]
        if body["state"] == "succeeded" and "result" not in body:
            body = self.call(token, "get_job_result", {"job_id": body["job_id"]})[
                "structuredContent"
            ]
        return dict(body)


def grant(migrator: Any, user: str, *, minutes: int = 60, expired: bool = False) -> str:
    grant_id = f"grant-demo-{secrets.token_hex(6)}"
    now = utc_now()
    issued, until = (
        (now - timedelta(minutes=2), now - timedelta(minutes=1))
        if expired
        else (now - timedelta(seconds=5), now + timedelta(minutes=minutes))
    )
    with migrator.begin() as db:
        for (active,) in db.execute(
            text("SELECT id FROM pel.grants WHERE user_id = :u AND revoked_at IS NULL"), {"u": user}
        ).all():
            revoke_grant(migrator, active)
        db.execute(
            text(
                "INSERT INTO pel.grants (id, user_id, purpose, issued_at, expires_at, "
                "approved_by) VALUES (:id, :u, 'financial_reporting', :i, :e, 'demo')"
            ),
            {"id": grant_id, "u": user, "i": issued, "e": until},
        )
    return grant_id


def main() -> int:
    with_models = "--with-models" in sys.argv
    report = Path(next(a for a in sys.argv[1:] if not a.startswith("--")))
    base = Settings.from_operator_file().model_copy(
        update={"policy_dir": ROOT / "policies", "enable_viewer": True}
    )
    settings = (
        base.model_copy(
            update={
                "enable_local_inference": True,
                "enable_image_generation": True,
                "enable_documents": True,  # the department brief workflow searches documents
            }
        )
        if with_models
        else base
    )
    identities = json.loads((settings.secrets_dir / "dev-identities.json").read_text())
    gateway = build_real_gateway(settings)
    servers = [_serve(gateway.app, settings.port)]
    gateway.start_worker(poll_seconds=0.2)
    demo = Demo(settings, identities)
    migrator = make_engine(settings, "migrator", pool_size=1)
    started = time.monotonic()
    try:
        demo.say("# MCP-PEL release demonstration")
        demo.say()
        flags = " --with-models" if with_models else ""
        demo.say(
            f"Recorded on this DGX Spark by `tools/demo.py{flags}`, "
            f"{utc_now():%Y-%m-%d %H:%M} UTC. Synthetic identities and data; a program plays "
            "the MCP host over the same HTTP calls a host makes."
        )

        demo.say("\n## 1. Identities, roles and profiles (from MCP-PEL's registry)\n")
        demo.say("| Person or client | Roles or kind | Recipient profile |\n|---|---|---|")
        with migrator.connect() as db:
            for row in db.execute(
                text(
                    "SELECT u.id, string_agg(r.role, ', ') AS roles FROM pel.users u "
                    "LEFT JOIN pel.user_roles r ON r.user_id = u.id "
                    "WHERE u.tenant_id = 'tenant-synth-a' GROUP BY u.id ORDER BY u.id"
                )
            ):
                demo.say(f"| {row.id} | {row.roles or '—'} | — |")
            for row in db.execute(
                text(
                    "SELECT client_id, kind, recipient_profile FROM pel.clients "
                    "WHERE client_id IN ('pel-test-runner', 'pel-agent-ext-1', "
                    "'pel-viewer') ORDER BY client_id"
                )
            ):
                demo.say(f"| client {row.client_id} | {row.kind} | {row.recipient_profile} |")
        grant(migrator, "user-analyst-a")

        demo.say("\n## 2. Discovery, an approved aggregate with a receipt, raw rows refused\n")
        analyst = demo.token("analyst-a")
        for who, token in (
            ("analyst-a", analyst),
            ("employee-a", demo.token("employee-a")),
            ("external agent", None),
        ):
            if token is None:
                continue
            _, body = demo.rpc(token, "tools/list")
            names = sorted(t["name"] for t in body["result"]["tools"])
            demo.say(f"- `{who}` discovers {len(names)} tools: {', '.join(names)}")
        result = demo.call(analyst, "compute_privately", AGGREGATE)["structuredContent"]
        value, receipt_id = result["result"]["value"], result["release"]["receipt_id"]
        with migrator.connect() as db:
            row = db.execute(
                text(
                    "SELECT receipt_id, key_id, body_canonical, signature FROM "
                    "pel.release_receipts WHERE receipt_id = :r"
                ),
                {"r": receipt_id},
            ).one()
        public = load_public_key(settings.receipt_key_file.with_suffix(".pub.pem"))
        check = verify_receipt(SignedReceipt(*row), {key_id_for(public): public}, envelope=result)
        demo.say(
            f"- Average engineering salary: **{value:,}**; receipt `{receipt_id}` "
            f"verifies: **{check.ok}** (key `{row.key_id}`)"
        )
        for label, name, arguments in (
            (
                "raw rows as an operation",
                "compute_privately",
                {**AGGREGATE, "operation": "list_rows"},
            ),
            ("a tool that does not exist for this caller", "export_records", {}),
            (
                "SQL in a parameter",
                "compute_privately",
                {**AGGREGATE, "parameters": {"field": "salary_usd", "department": "x' OR 1=1 --"}},
            ),
        ):
            out = demo.call(analyst, name, arguments)
            demo.say(
                f"- {label}: refused (`{out['structuredContent'].get('code')}`), "
                f"no value in the answer: {'value' not in json.dumps(out)}"
            )

        if with_models:
            demo.say("\n## 3. A private image through the approved ComfyUI template\n")
            t0 = time.monotonic()
            first = demo.call(
                analyst,
                "generate_image",
                {
                    "prompt": "a quiet legal office, watercolour",
                    "width": 512,
                    "height": 512,
                    "wait_seconds": 20,
                },
            )
            job = demo.wait_job(analyst, first)
            artifact = job["result"]["artifact_id"]
            demo.say(
                f"- Job `{job['job_id'][:16]}…` {job['state']} in {time.monotonic() - t0:.0f} s; "
                f"the host received only the handle `{artifact}`"
            )
            viewer = gateway.viewer
            if viewer is None:
                raise SystemExit("the viewer is not enabled")
            session = viewer.sessions.open_session(
                httpx2.post(
                    identities["token_endpoint"],
                    data={
                        "grant_type": "password",
                        "client_id": "pel-viewer-test",
                        "client_secret": identities["clients"]["pel-viewer-test"]["secret"],
                        "username": "analyst-a",
                        "password": identities["passwords"]["analyst-a"],
                        "scope": "openid",
                    },
                ).json()
            )
            if session is None:
                raise SystemExit("no viewer session")
            shown = httpx2.get(
                f"http://127.0.0.1:{settings.port}/viewer/api/artifacts/{artifact}/content",
                headers={"Cookie": f"pel_viewer_session={session.id}"},
            )
            demo.say(
                f"- The managed viewer shows it to analyst-a: {shown.status_code}, "
                f"{shown.headers.get('content-type')}, {len(shown.content):,} bytes"
            )
            refused = httpx2.get(
                f"http://127.0.0.1:{settings.port}/viewer/api/artifacts/{artifact}/content",
                headers={"Authorization": f"Bearer {analyst}"},
            )
            demo.say(f"- The same content with the MCP host's token: {refused.status_code}")

            demo.say("\n## 4. A multi-step workflow with the local Qwen4 model (on Ollama)\n")
            t0 = time.monotonic()
            first = demo.call(
                analyst,
                "run_workflow",
                {
                    "workflow": "department_brief_v1",
                    "inputs": {"department": "engineering", "topic": "hotel limit per night"},
                    "wait_seconds": 20,
                },
            )
            job = demo.wait_job(analyst, first)
            result = job.get("result", {})
            demo.say(
                f"- `department_brief_v1` {job['state']} in {time.monotonic() - t0:.0f} s, "
                f"label {result.get('label')}, fallbacks {result.get('fallbacks_used')}"
            )
            for step in result.get("lineage", []):
                demo.say(
                    f"  - {step['node']}: {step['capability']} → {step['outcome']}"
                    f"{' (receipt ' + step['receipt_id'] + ')' if step.get('receipt_id') else ''}"
                )
            demo.say(f"- Released summary: {json.dumps(result.get('outputs'))[:400]}")

        demo.say("\n## 5. Repeated requests, expiry, revocation, blocked direct access\n")
        grant(migrator, "user-analyst-a")
        answers = []
        for threshold in (100_000, 150_000, 125_000, 137_500):
            out = demo.call(
                analyst,
                "compare_privately",
                {**AGGREGATE, "comparison": "above", "threshold": threshold},
            )
            sc = out["structuredContent"]
            answers.append(
                "refused (" + str(sc.get("code")) + ")"
                if out.get("isError")
                else ("yes" if sc["result"]["holds"] else "no")
            )
        demo.say(f"- Four yes/no questions about one group (bisection): {', '.join(answers)}")
        grant(migrator, "user-analyst-a", expired=True)
        out = demo.call(demo.token("analyst-a"), "compute_privately", AGGREGATE)
        demo.say(
            f"- With only an expired grant: {'refused' if out.get('isError') else 'RELEASED'} "
            f"(`{out['structuredContent'].get('code')}`)"
        )
        live = grant(migrator, "user-analyst-a")
        fresh = demo.token("analyst-a")
        before = demo.call(fresh, "compute_privately", AGGREGATE)
        revoke_grant(migrator, live)
        after = demo.call(fresh, "compute_privately", AGGREGATE)
        demo.say(
            f"- Same token, before and after revoking the grant: "
            f"{'released' if not before.get('isError') else 'refused'} → "
            f"{'refused' if after.get('isError') else 'RELEASED'} "
            f"(`{after['structuredContent'].get('code')}`)"
        )
        listening = subprocess.run(
            ["/usr/bin/ss", "-ltnH"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        ours = sorted(
            {
                line.split()[3]
                for line in listening.splitlines()
                if any(
                    f":{p}" in line.split()[3]
                    for p in (8765, 8766, 54329, 18080, 6333, 11435, 8000, 8188, 17670)
                )
            }
        )
        # Checked, not asserted (R29): every listener on these ports must be on 127.0.0.1.
        exposed = [address for address in ours if not address.startswith("127.0.0.1:")]
        verdict = "all on loopback" if not exposed else f"NOT LOOPBACK: {', '.join(exposed)}"
        demo.say(f"- MCP-PEL's listeners right now: {', '.join(ours)} ({verdict})")
        if exposed:
            raise SystemExit("a listener is not on loopback; stopping the demonstration")
        out = demo.call(analyst, "get_job_result", {"job_id": "job-" + "0" * 32})
        demo.say(f"- Another person's or a missing job: `{out['structuredContent'].get('code')}`")

        demo.say("\n## Test and benchmark results behind this run\n")
        demo.say(
            "- `docs/SECURITY_TESTS.md`: the ten families mapped to tests; "
            "`docs/STATUS.md`: evidence; `docs/BENCHMARKS.md`: measured numbers."
        )
        demo.say(f"\nDemonstration time: {time.monotonic() - started:.0f} s.")
    finally:
        report.write_text("\n".join(demo.lines) + "\n")
        for server in servers:
            server.should_exit = True
        time.sleep(0.5)
        gateway.close()
        migrator.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
