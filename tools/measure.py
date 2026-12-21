"""Measure MCP-PEL's control-plane costs on this Spark (stabilization, request section 11).

Runs the real-mode gateway in this process against the running stack (PostgreSQL, Keycloak,
Qdrant), with synthetic identities and data, and plays the MCP host over HTTP. No model is
started. Prints a Markdown table of measured numbers and writes the raw samples as JSON.

    uv run python tools/measure.py <report.json>

What is measured (each over real loopback HTTP unless noted):
- authentication: a request with no token refused; tools/list with a valid token (token check,
  registry identity, one policy decision per tool);
- policy evaluation: one Cedar decision in process (no I/O);
- tool latency: list_capabilities, compute_privately (a released aggregate with its receipt);
- security overhead: compute_privately end to end minus the same aggregate read directly from
  PostgreSQL through the query role (both measured);
- cancellation: cancel_job on a running job until its status reads canceled;
- revocation: the grant revoked in the registry, then the very next call;
- job throughput: 16 short mock jobs from two people through the gateway's two workers;
- crash recovery: a job claimed by a worker that then dies, until a live worker finishes it.
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from tools.browser_harness import _serve  # noqa: E402
from tools.demo import Demo, grant  # noqa: E402

from pel_core.cli import revoke_grant  # noqa: E402
from pel_core.db.engine import make_engine  # noqa: E402
from pel_core.gateway.app import build_real_gateway  # noqa: E402
from pel_core.runtime.postgres_finance import PostgresFinanceStore  # noqa: E402
from pel_core.schemas import RecipientProfile, TrustedContext  # noqa: E402
from pel_core.settings import Settings  # noqa: E402

TENANT = "tenant-synth-a"
COUNT = {
    "resource": "finance_db",
    "operation": "count",
    "parameters": {"field": "salary_usd", "department": "engineering"},
}


def stats(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "p50_ms": round(statistics.median(ordered) * 1000, 2),
        "p95_ms": round(ordered[max(0, int(0.95 * (len(ordered) - 1)))] * 1000, 2),
        "max_ms": round(ordered[-1] * 1000, 2),
    }


def timed(fn: Any, n: int) -> list[float]:
    samples = []
    for _ in range(n):
        started = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - started)
    return samples


def analyst_context(grant_id: str) -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="user-analyst-a", tenant_id=TENANT, roles=frozenset({"financial_analyst"}),
        client_id="pel-test-runner", device_id="device-measure", device_enrolled=True,
        session_id="session-measure", recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now, expires_at=now + timedelta(minutes=5), policy_version="pv-measure",
        purpose="financial_reporting", grant_id=grant_id,
    )  # fmt: skip


def wait_state(demo: Demo, token: str, job_id: str, states: set[str], seconds: float) -> str:
    deadline = time.monotonic() + seconds
    while True:
        state = demo.call(token, "get_job_status", {"job_id": job_id})["structuredContent"]["state"]
        if state in states or time.monotonic() > deadline:
            return str(state)
        time.sleep(0.01)


def main() -> int:
    report = Path(sys.argv[1])
    settings = Settings.from_operator_file().model_copy(update={"policy_dir": ROOT / "policies"})
    identities = json.loads((settings.secrets_dir / "dev-identities.json").read_text())
    gateway = build_real_gateway(settings)
    server = _serve(gateway.app, settings.port)
    demo = Demo(settings, identities)
    migrator = make_engine(settings, "migrator", pool_size=1)
    results: dict[str, Any] = {"measured_at": datetime.now(UTC).isoformat()}
    try:
        grant_id = grant(migrator, "user-analyst-a")
        analyst = demo.token("analyst-a")
        colleague = demo.token("employee-a")

        # Crash recovery, first, before any live worker runs: a worker claims a job and dies
        # (never heartbeats or finishes). The gateway's workers then reconcile and retry it.
        owner = analyst_context(grant_id)
        crashed = gateway.jobs.submit(
            owner, "mock_long_task", {"duration_ms": 50, "value": 9}, side_effect="none",
            idempotency_key="measure-crash-" + datetime.now(UTC).strftime("%H%M%S%f"),
        )  # fmt: skip
        lost = gateway.jobs.claim("worker-that-dies", ["mock_long_task"], timedelta(seconds=2))
        if lost is None or lost.id != crashed.id:
            raise SystemExit("another worker took the job: crash recovery not measured")
        expiry = time.perf_counter() + 2.0
        gateway.start_worker(poll_seconds=0.05)
        final = wait_state(demo, analyst, crashed.id, {"succeeded", "failed"}, 60)
        results["crash_recovery"] = {
            "seconds_after_lease_expiry": round(time.perf_counter() - expiry, 2),
            "final_state": final, "lease_seconds": 2,
        }  # fmt: skip

        def refused() -> None:
            with httpx2.Client(timeout=10) as http:
                status = http.post(demo.url, json={"jsonrpc": "2.0", "id": 1,
                                                   "method": "tools/list"}).status_code  # fmt: skip
            if status != 401:
                raise SystemExit(f"a request without a token got {status}")

        results["auth_refused_no_token"] = stats(timed(refused, 50))
        results["tools_list_authenticated"] = stats(
            timed(lambda: demo.rpc(analyst, "tools/list"), 50)
        )
        ctx = analyst_context(grant_id)
        results["policy_decision_in_process"] = stats(
            timed(lambda: gateway.policy_engine.allow_execution(ctx, "compute_privately"), 2000)
        )
        results["list_capabilities"] = stats(
            timed(lambda: demo.call(analyst, "list_capabilities", {}), 50)
        )

        refusals = 0

        def released() -> None:
            nonlocal refusals
            if demo.call(analyst, "compute_privately", COUNT).get("isError"):
                refusals += 1

        results["compute_privately_released"] = stats(timed(released, 30))
        results["compute_privately_refusals"] = refusals
        direct = PostgresFinanceStore(gateway.query_engine)
        results["aggregate_direct_db"] = stats(timed(
            lambda: direct.aggregate(tenant_id=TENANT, field="salary_usd",
                                     department="engineering"), 30))  # fmt: skip
        results["security_overhead_p50_ms"] = round(
            results["compute_privately_released"]["p50_ms"]
            - results["aggregate_direct_db"]["p50_ms"], 2,
        )  # fmt: skip

        # Cancellation of a running job.
        job = demo.call(analyst, "submit_mock_task", {"duration_ms": 60_000, "value": 7})
        job_id = job["structuredContent"]["job_id"]
        wait_state(demo, analyst, job_id, {"running"}, 30)
        started = time.perf_counter()
        demo.call(analyst, "cancel_job", {"job_id": job_id})
        final = wait_state(demo, analyst, job_id, {"canceled", "succeeded", "failed"}, 30)
        results["cancel_running_job"] = {
            "seconds": round(time.perf_counter() - started, 3), "final_state": final,
        }  # fmt: skip

        # Job throughput: 16 jobs of 200 ms from two people, two workers.
        submitted = []
        started = time.perf_counter()
        for token in (analyst, colleague):
            for value in range(8):
                body = demo.call(token, "submit_mock_task", {"duration_ms": 200, "value": value})
                submitted.append((token, body["structuredContent"]["job_id"]))
        states = [wait_state(demo, t, j, {"succeeded", "failed"}, 120) for t, j in submitted]
        elapsed = time.perf_counter() - started
        results["job_throughput"] = {
            "jobs": len(submitted), "succeeded": states.count("succeeded"),
            "seconds": round(elapsed, 2), "jobs_per_second": round(len(submitted) / elapsed, 2),
            "workers": (sum(p.workers for p in gateway.jobs.pools.pools.values())
                        if gateway.jobs.pools else gateway.worker_count), "job_duration_ms": 200,
        }  # fmt: skip

        # Revocation: the grant is revoked, then the very next call.
        if demo.call(analyst, "compute_privately", COUNT).get("isError"):
            raise SystemExit("the release before revocation was refused")
        started = time.perf_counter()
        revoke_grant(migrator, grant_id)
        after = demo.call(analyst, "compute_privately", COUNT)
        results["revocation_next_call"] = {
            "seconds_revoke_to_refusal": round(time.perf_counter() - started, 3),
            "refused": bool(after.get("isError")),
            "code": after["structuredContent"].get("code"),
        }  # fmt: skip
    finally:
        server.should_exit = True
        gateway.close()
        migrator.dispose()
    report.write_text(json.dumps(results, indent=2) + "\n")
    print("| Measurement | Result |\n|---|---|")
    for key, value in results.items():
        print(f"| {key} | {json.dumps(value)} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
