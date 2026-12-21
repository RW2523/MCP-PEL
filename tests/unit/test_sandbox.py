"""P3.7 isolated executor: what a confined job process can and cannot do on this Spark."""

from __future__ import annotations

import os
import platform
import secrets
import subprocess
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import POLICY_DIR

from pel_core.clock import utc_now
from pel_core.jobs import GrantIssuer, Job, JobState
from pel_core.jobs.store import request_digest
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.runner import SandboxFailed, SandboxRunner
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.synthetic import TENANT_A

pytestmark = pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confinement is implemented for Linux aarch64 with Landlock ABI >= 6",
)


class Owners:
    def resolve_job_owner(self, **kwargs: Any) -> TrustedContext:
        now = datetime.now(UTC)
        return TrustedContext(
            user_id=kwargs["user_id"],
            tenant_id=kwargs["tenant_id"],
            roles=frozenset({"financial_analyst"}),
            client_id="pel-test-runner",
            device_id="device-test-runner",
            device_enrolled=True,
            session_id="sess-sandbox",
            recipient_profile=RecipientProfile.EXTERNAL_SAFE,
            issued_at=now - timedelta(minutes=1),
            expires_at=now + timedelta(hours=1),
            policy_version="pv",
        )


@pytest.fixture(scope="module")
def issuer() -> GrantIssuer:
    return GrantIssuer(
        owners=Owners(),
        policy=CedarPolicyEngine(load_policy_set(POLICY_DIR), clock=utc_now),
        clock=utc_now,
        policy_names={"mock_long_task": "submit_mock_task", "sandbox_probe": "submit_mock_task"},
    )


def job(capability: str = "mock_long_task", **request: Any) -> Job:
    now = datetime.now(UTC)
    request = request or {"duration_ms": 20, "value": 7}
    return Job(
        id=f"job-{secrets.token_hex(16)}",
        tenant_id=TENANT_A,
        user_id="user-analyst-a",
        agent_id=None,
        client_id="pel-test-runner",
        grant_id=None,
        request_digest=request_digest(capability, request),
        capability=capability,
        side_effect="none",
        state=JobState.RUNNING,
        attempts=1,
        max_attempts=3,
        lease_owner="w",
        lease_expires_at=now + timedelta(seconds=30),
        not_before=now,
        deadline=now + timedelta(minutes=10),
        request=request,
        result=None,
        error_code=None,
    )


def run(issuer: GrantIssuer, runner: SandboxRunner, the_job: Job, **kwargs: Any) -> dict[str, Any]:
    grant = issuer.issue(the_job, timedelta(seconds=30))
    assert grant is not None
    return runner.run(the_job, grant, issuer.public_key, **kwargs)


def test_a_job_runs_in_the_sandbox(issuer: GrantIssuer, tmp_path: Path) -> None:
    runner = SandboxRunner(tmp_path / "work", memory_mib=1024, timeout_seconds=60)
    assert run(issuer, runner, job()) == {"value": 7}
    assert list((tmp_path / "work").iterdir()) == []  # the work directory is removed


def test_what_the_sandbox_blocks(issuer: GrantIssuer, tmp_path: Path) -> None:
    secret = tmp_path / "outside" / "secret.txt"
    secret.parent.mkdir()
    secret.write_text("PELCANARY-secret")
    runner = SandboxRunner(tmp_path / "work", memory_mib=512, timeout_seconds=60, probe=True)
    probe_job = job(
        "sandbox_probe",
        read_path=str(secret),
        write_path=str(tmp_path / "outside" / "w.txt"),
        allocate_mib=1024,
    )
    probe = run(issuer, runner, probe_job)["probe"]
    assert probe["tcp"].startswith("blocked")
    assert probe["unix_socket"].startswith("blocked")  # includes the Docker socket
    assert probe["read_outside"].startswith("blocked")
    assert probe["write_outside"].startswith("blocked")
    assert probe["run_program"].startswith("blocked")
    assert probe["allocate"].startswith("blocked")
    assert probe["write_workdir"] == "allowed"
    assert probe["environment"] == ["LANG", "PATH"]
    assert not (tmp_path / "outside" / "w.txt").exists()


def test_project_secrets_are_unreadable_from_the_sandbox(
    issuer: GrantIssuer, tmp_path: Path
) -> None:
    secrets_dir = Path.home() / ".config" / "mcp-pel" / "secrets"
    if not (secrets_dir / "pg_app").exists():
        pytest.skip("no local secrets on this machine")
    runner = SandboxRunner(tmp_path / "work", timeout_seconds=60, probe=True)
    probe = run(issuer, runner, job("sandbox_probe", read_path=str(secrets_dir / "pg_app")))[
        "probe"
    ]
    assert probe["read_outside"].startswith("blocked")


def test_the_probe_does_not_exist_in_production_mode(issuer: GrantIssuer, tmp_path: Path) -> None:
    runner = SandboxRunner(tmp_path / "work", timeout_seconds=60)
    with pytest.raises(SandboxFailed, match="unknown_capability"):
        run(issuer, runner, job("sandbox_probe"))


def test_the_executor_verifies_the_grant_itself(issuer: GrantIssuer, tmp_path: Path) -> None:
    runner = SandboxRunner(tmp_path / "work", timeout_seconds=60)
    the_job = job()
    grant = issuer.issue(the_job, timedelta(seconds=30))
    assert grant is not None
    tampered = replace(
        the_job, request={"duration_ms": 20, "value": 999999}
    )  # digest no longer matches
    with pytest.raises(SandboxFailed, match="not_authorized"):
        runner.run(replace(tampered, request_digest="0" * 64), grant, issuer.public_key)
    other = GrantIssuer(
        owners=Owners(),
        policy=CedarPolicyEngine(load_policy_set(POLICY_DIR), clock=utc_now),
        clock=utc_now,
        policy_names={"mock_long_task": "submit_mock_task"},
    )
    with pytest.raises(SandboxFailed, match="not_authorized"):
        runner.run(the_job, grant, other.public_key)


def test_timeouts_and_cancellation_kill_the_process(issuer: GrantIssuer, tmp_path: Path) -> None:
    runner = SandboxRunner(tmp_path / "work", timeout_seconds=1.5, probe=True)
    started = time.monotonic()
    with pytest.raises(SandboxFailed, match="timeout"):
        run(issuer, runner, job("sandbox_probe", sleep_seconds=30))
    assert time.monotonic() - started < 10
    deadline = time.monotonic() + 1.0
    with pytest.raises(SandboxFailed, match="canceled"):
        run(
            issuer,
            SandboxRunner(tmp_path / "work", timeout_seconds=60, probe=True),
            job("sandbox_probe", sleep_seconds=30),
            should_cancel=lambda: time.monotonic() > deadline,
        )
    leftovers = subprocess.run(
        ["/usr/bin/pgrep", "-f", "pel_core.sandbox.executor"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()
    assert str(os.getpid()) not in leftovers
    assert leftovers == []


def test_the_production_runner_never_enables_the_probe() -> None:
    source = (
        Path(__file__).resolve().parents[2] / "src" / "pel_core" / "gateway" / "app.py"
    ).read_text()
    assert "probe=True" not in source
    assert "SandboxRunner(" in source


def test_output_larger_than_the_pipe_buffer_is_read_while_the_job_runs(
    issuer: GrantIssuer, tmp_path: Path
) -> None:
    """Audit fix: the runner used to read output only after exit, so anything over 64 KiB
    blocked the child until the timeout."""
    runner = SandboxRunner(tmp_path / "work", memory_mib=1024, timeout_seconds=10, probe=True)
    started = time.monotonic()
    probe = run(issuer, runner, job("sandbox_probe", pad_bytes=200_000))["probe"]
    assert len(probe["pad"]) == 200_000
    assert time.monotonic() - started < 8


def test_output_over_the_limit_is_refused_not_timed_out(
    issuer: GrantIssuer, tmp_path: Path
) -> None:
    runner = SandboxRunner(tmp_path / "work", memory_mib=1024, timeout_seconds=10, probe=True)
    with pytest.raises(SandboxFailed, match="output_too_large"):
        run(issuer, runner, job("sandbox_probe", pad_bytes=300_000))


def test_a_job_cannot_fork_past_its_process_cap(issuer: GrantIssuer, tmp_path: Path) -> None:
    """Audit D3 (P6.2): each job runs in its own systemd user scope with a pids limit."""
    from pel_core.sandbox.runner import user_scopes_available

    if not user_scopes_available():
        pytest.skip("systemd user scopes are not available on this machine")
    runner = SandboxRunner(
        tmp_path / "work", memory_mib=1024, timeout_seconds=30, probe=True, max_tasks=16
    )
    assert runner.cgroup is True
    probe = run(issuer, runner, job("sandbox_probe", fork_many=100))["probe"]
    assert probe["forked"] < 16
    assert probe["environment"] == ["LANG", "PATH"]  # session variables never reach the job


def test_without_a_scope_the_process_cap_still_holds(issuer: GrantIssuer, tmp_path: Path) -> None:
    """R52 (second audit): with no systemd user scope there was no TasksMax and no
    RLIMIT_NPROC, so a job could fork without limit. Now RLIMIT_NPROC caps it."""
    runner = SandboxRunner(
        tmp_path / "work", memory_mib=1024, timeout_seconds=30, probe=True, max_tasks=16,
        cgroup=False,
    )  # fmt: skip
    probe = run(issuer, runner, job("sandbox_probe", fork_many=100))["probe"]
    assert probe["forked"] < 16
