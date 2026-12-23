"""Final stabilization: severe violations become incidents (blueprint threat model).

Unit level: which failures are severe, that incidents carry codes only, and that the console
turns them into a critical alert. Quarantine against PostgreSQL is in
``tests/services/test_final_incidents.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from pel_core.adapters import AdapterRefused
from pel_core.errors import PelError
from pel_core.gateway.app import DevGateway
from pel_core.incidents import SEVERE_EGRESS, SecurityIncident
from pel_core.jobs.grants import SignedGrant
from pel_core.sandbox import isolated_adapter
from pel_core.sandbox.runner import SandboxFailed
from pel_core.schemas import ErrorCode, TrustedContext
from pel_core.system.alerts import evaluate

SNAPSHOT: dict[str, Any] = {"memory": {}, "gpu": {}, "disk": {}}


class Recorder:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str, dict[str, Any]]] = []

    def record(self, kind: str, reason: str, **where: Any) -> str:
        self.seen.append((kind, reason, where))
        return "inc-" + "0" * 32


def _wrapped(monkeypatch: pytest.MonkeyPatch, code: str, tmp_path: Path) -> Any:
    """An IsolatedAdapter whose confined child fails with ``code``; grant pre-check passes."""

    class Inner:
        app_id = "ollama"

    key = Ed25519PrivateKey.generate().public_key()
    adapter = isolated_adapter.IsolatedAdapter(
        Inner(),  # type: ignore[arg-type]
        "ollama", lambda: key, tmp_path / "work", cgroup=False, require_limits=False,
    )  # fmt: skip

    def fail(*_: Any, **__: Any) -> Any:
        raise SandboxFailed(code)

    class Verifier:
        def __init__(self, *_: Any) -> None:
            pass

        def signed_body(self, grant: SignedGrant) -> dict[str, Any]:
            return {"capability": "generate_text"}

    monkeypatch.setattr(isolated_adapter, "run_confined", fail)
    monkeypatch.setattr(isolated_adapter, "GrantVerifier", Verifier)
    return adapter


@pytest.mark.parametrize(
    ("code", "kind"),
    [("not_authorized", "forged_or_expired_grant"), ("confinement_failed", "confinement_failed")],
)
def test_a_confined_step_that_rejects_its_grant_or_cannot_confine_is_an_incident(
    monkeypatch: pytest.MonkeyPatch, code: str, kind: str, tmp_path: Path
) -> None:
    adapter = _wrapped(monkeypatch, code, tmp_path)
    grant = SignedGrant("xg-1", "k", "{}", "s")
    with pytest.raises(SecurityIncident) as caught:
        adapter.execute("ollama.chat", {}, grant)
    assert caught.value.kind == kind


@pytest.mark.parametrize("code", ["timeout", "output_too_large", "refused:invalid_parameters"])
def test_ordinary_step_failures_stay_ordinary_refusals(
    monkeypatch: pytest.MonkeyPatch, code: str, tmp_path: Path
) -> None:
    adapter = _wrapped(monkeypatch, code, tmp_path)
    with pytest.raises(AdapterRefused):
        adapter.execute("ollama.chat", {}, SignedGrant("xg-1", "k", "{}", "s"))


def test_a_grant_the_gateway_itself_rejects_is_a_refusal_not_an_incident(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    adapter = _wrapped(monkeypatch, "not_authorized", tmp_path)

    class Expired:
        def __init__(self, *_: Any) -> None:
            pass

        def signed_body(self, grant: SignedGrant) -> None:
            return None  # expired or revoked as the gateway sees it: a job winding down

    monkeypatch.setattr(isolated_adapter, "GrantVerifier", Expired)
    with pytest.raises(AdapterRefused, match="not_authorized"):
        adapter.execute("ollama.chat", {}, SignedGrant("xg-1", "k", "{}", "s"))


def test_an_incident_reason_is_always_a_code() -> None:
    assert SecurityIncident("egress_refused", "private data: salary 120000").reason == "severe"
    assert SecurityIncident("egress_refused", "address_refused").reason == "address_refused"


def test_only_ssrf_shaped_egress_refusals_are_severe() -> None:
    assert {"unknown_destination", "address_refused", "redirect_refused"} == SEVERE_EGRESS
    assert "too_large" not in SEVERE_EGRESS
    assert "connection_failed" not in SEVERE_EGRESS


def test_an_output_schema_violation_is_recorded(gateway: DevGateway, context_for: Any) -> None:
    ctx: TrustedContext = context_for("analyst")
    service: Any = gateway.service
    recorder = Recorder()
    service._incidents = recorder
    service._handlers["list_capabilities"] = lambda *_: {"capabilities": [], "leak": "x"}
    with pytest.raises(PelError) as caught:
        gateway.service.call(ctx, "list_capabilities", {})
    assert caught.value.code is ErrorCode.INTERNAL_ERROR
    assert [(k, r) for k, r, _ in recorder.seen] == [("output_schema_violation", "schema_mismatch")]
    assert recorder.seen[0][2]["capability"] == "list_capabilities"
    assert "x" not in repr(recorder.seen)  # the offending content is never recorded


def test_recent_incidents_raise_one_critical_alert_per_kind() -> None:
    found = evaluate(SNAPSHOT, incidents={"egress_refused": 2, "confinement_failed": 0})
    incidents = [a for a in found if a.rule == "security_incident"]
    assert len(incidents) == 1
    assert incidents[0].severity == "critical"
    assert incidents[0].value == 2
    assert "egress_refused" in incidents[0].message
    assert not [a for a in evaluate(SNAPSHOT) if a.rule == "security_incident"]
