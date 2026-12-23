"""Extended stability run (final stabilization): a real gateway under steady mixed load.

    uv run python tools/soak.py --minutes 30 [--with-model]

Builds the real-mode gateway against the local PostgreSQL and Keycloak (synthetic users only),
starts its workers, and for the given time keeps a steady mix going: released aggregates and
yes/no answers, the test job (``PEL_ENABLE_MOCK_JOBS`` is set for this process only), private
artifacts written, listed and deleted, and with ``--with-model`` text generation through a
confined step on MCP-PEL's own Ollama. Every 30 s it samples the gateway process (resident memory,
threads, open files), the host's available memory, leftover confined-step processes and database
connections. It writes one JSON report to ``var/soak/``: per-operation counts, failures and p50 /
p95 latency, the samples, and whether anything grew without bound.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import statistics
import subprocess
import threading
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]


def _ctx(
    grant_id: str,
    user: str = "user-analyst-a",
    roles: frozenset[str] = frozenset({"financial_analyst"}),
) -> Any:
    from pel_core.schemas import RecipientProfile, TrustedContext

    now = datetime.now(UTC)
    return TrustedContext(
        user_id=user,
        tenant_id="tenant-synth-a",
        roles=roles,
        client_id="pel-test-runner",
        device_id="device-test-runner",
        device_enrolled=True,
        session_id="sess-soak",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=12),
        policy_version="pv-soak",
        grant_id=grant_id,
        purpose="financial_reporting",
    )


def _proc(pid: int) -> dict[str, int]:
    status = dict(
        line.split(":", 1)
        for line in Path(f"/proc/{pid}/status").read_text().splitlines()
        if ":" in line
    )
    return {
        "rss_mib": int(status["VmRSS"].split()[0]) // 1024,
        "threads": int(status["Threads"].strip()),
        "open_files": len(os.listdir(f"/proc/{pid}/fd")),
    }


def _mem_available_mib() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return -1


def _leftover_steps() -> int:
    argv = ["/usr/bin/pgrep", "-cf", "pel_core.sandbox.adapter_executor"]
    out = subprocess.run(argv, capture_output=True, text=True, check=False).stdout.strip()  # noqa: S603
    return int(out or 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=30.0)
    parser.add_argument("--with-model", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "var" / "soak")
    args = parser.parse_args()

    from pel_core.adapters.ollama import OllamaAdapter
    from pel_core.errors import PelError
    from pel_core.gateway.app import build_real_gateway
    from pel_core.settings import Settings

    settings = Settings.from_operator_file().model_copy(
        update={"enable_mock_jobs": True, "enable_local_inference": args.with_model}
    )
    gateway = build_real_gateway(
        settings, adapters={"ollama": OllamaAdapter()} if args.with_model else None
    )
    gateway.start_worker(poll_seconds=0.2)
    pid = os.getpid()
    latencies: dict[str, list[float]] = defaultdict(list)
    failures: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    samples: list[dict[str, Any]] = []
    stop = threading.Event()
    # A synthetic grant for the synthetic analyst, as the service tests issue them. The release
    # ledger caps what one grant may release, so "denied" late in a long run is the ledger working.
    import sys

    sys.path.insert(0, str(ROOT))
    from tests.services.conftest import new_grant

    from pel_core.db.engine import make_engine

    migrator = make_engine(settings, "migrator", pool_size=1)
    analyst = _ctx(new_grant(migrator, "user-analyst-a", minutes=int(args.minutes) + 30))
    migrator.dispose()

    def key() -> str:
        return f"soak-{secrets.token_hex(8)}"

    def call(name: str, arguments: dict[str, Any]) -> Any:
        return gateway.service.call(analyst, name, arguments)

    def timed(name: str, call: Any) -> Any:
        started = time.monotonic()
        try:
            out = call()
        except PelError as error:
            failures[name][error.code.value] += 1
            return None
        except Exception as error:
            failures[name][type(error).__name__] += 1
            return None
        latencies[name].append(time.monotonic() - started)
        return out

    def aggregates() -> None:
        departments = ["engineering", "sales", "finance"]
        i = 0
        while not stop.is_set():
            department = departments[i % len(departments)]
            timed(
                "compute_privately",
                lambda d=department: gateway.service.call(
                    analyst,
                    "compute_privately",
                    {
                        "operation": "calculate_average",
                        "resource": "finance_db",
                        "parameters": {"field": "salary_usd", "department": d},
                    },
                ),
            )
            timed(
                "list_capabilities", lambda: gateway.service.call(analyst, "list_capabilities", {})
            )
            i += 1
            stop.wait(0.5)

    def jobs() -> None:
        while not stop.is_set():
            out = timed(
                "submit_mock_task",
                lambda: gateway.service.call(
                    analyst,
                    "submit_mock_task",
                    {"duration_ms": 200, "value": 7, "idempotency_key": key()},
                ),
            )
            if out is not None:
                job_id = out["job_id"]
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not stop.is_set():
                    state = timed(
                        "get_job_status",
                        lambda j=job_id: gateway.service.call(
                            analyst, "get_job_status", {"job_id": j}
                        ),
                    )
                    if state is not None and state["state"] in ("succeeded", "failed", "canceled"):
                        failures["mock_job_outcome"][state["state"]] += (
                            0 if state["state"] == "succeeded" else 1
                        )
                        break
                    stop.wait(0.2)
            stop.wait(0.5)

    def artifacts() -> None:
        while not stop.is_set():
            stored = timed(
                "store_artifact",
                lambda: call(
                    "store_artifact",
                    {
                        "media_type": "text/plain",
                        "label": "L2",
                        "content_base64": "c3lub2s=",
                        "ttl_days": 1,
                    },
                ),
            )
            timed("list_artifacts", lambda: gateway.service.call(analyst, "list_artifacts", {}))
            if stored is not None:
                timed(
                    "delete_artifact",
                    lambda a=stored["artifact_id"]: gateway.service.call(
                        analyst, "delete_artifact", {"artifact_id": a}
                    ),
                )
            stop.wait(1.0)

    def text_jobs() -> None:
        while not stop.is_set():
            timed(
                "generate_text",
                lambda: gateway.service.call(
                    analyst,
                    "generate_text",
                    {"prompt": "Reply with the word ok.", "max_tokens": 8, "wait_seconds": 20},
                ),
            )
            stop.wait(5.0)

    threads = [threading.Thread(target=f, daemon=True) for f in (aggregates, jobs, artifacts)]
    if args.with_model:
        threads.append(threading.Thread(target=text_jobs, daemon=True))
    started = time.monotonic()
    for thread in threads:
        thread.start()
    try:
        while time.monotonic() - started < args.minutes * 60:
            with gateway.app_engine.connect() as db:
                connections = db.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
                ).scalar_one()
            samples.append(
                {
                    "t": round(time.monotonic() - started),
                    **_proc(pid),
                    "mem_available_mib": _mem_available_mib(),
                    "leftover_steps": _leftover_steps(),
                    "db_connections": connections,
                }
            )
            time.sleep(30)
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=70)
        gateway.close()

    def growth(key: str) -> float:
        half = max(len(samples) // 2, 1)
        first, last = samples[:half], samples[half:] or samples[-1:]
        return round(
            statistics.mean(s[key] for s in last) - statistics.mean(s[key] for s in first), 1
        )

    report = {
        "started": datetime.now(UTC).isoformat(),
        "minutes": args.minutes,
        "with_model": args.with_model,
        "operations": {
            name: {
                "count": len(v),
                "p50_ms": round(statistics.median(v) * 1000, 1),
                "p95_ms": round(sorted(v)[int(len(v) * 0.95) - 1] * 1000, 1)
                if len(v) >= 20
                else None,
            }
            for name, v in latencies.items()
            if v
        },
        # RELEASE_DENIED late in a run is the release ledger capping one grant, as designed.
        "refusals_and_failures": {k: dict(v) for k, v in failures.items() if any(v.values())},
        "samples": samples,
        "growth_second_half_vs_first": {
            k: growth(k) for k in ("rss_mib", "threads", "open_files", "db_connections")
        },
        "max_leftover_steps": max((s["leftover_steps"] for s in samples), default=0),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"soak-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                k: report[k]
                for k in (
                    "operations",
                    "refusals_and_failures",
                    "growth_second_half_vs_first",
                    "max_leftover_steps",
                )
            },
            indent=2,
        )
    )
    print(f"report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
