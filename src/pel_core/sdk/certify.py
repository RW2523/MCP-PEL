"""Adapter certification (ADR-0040): one report that names every gap.

Static checks run for every manifest, here or on the Spark: the manifest is valid and safe, its
tools are real, their release formats are declared, and each job a tool submits is registered in
every place the gateway needs. Dynamic checks run an adapter's lifecycle and refusals; device
adapters run them only on the Spark.
"""

from __future__ import annotations

import threading
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pel_core.adapters.base import AdapterCanceled, AdapterRefused, ApplicationAdapter
from pel_core.adapters.contracts import AdapterManifest
from pel_core.adapters.manifests import ManifestError, load_manifest
from pel_core.jobs.grants import SignedGrant

REPO = Path(__file__).resolve().parents[3]
TEST_GRANT = SignedGrant(grant_id="xg-certify", key_id="ed25519-certify", body_canonical="{}",
                         signature="x")  # fmt: skip
"""A shape-only grant: dynamic certification proves refusals, it never reaches real data."""


@dataclass(frozen=True)
class Finding:
    check: str
    detail: str


@dataclass
class Report:
    app_id: str
    checked: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.findings

    def fail(self, check: str, detail: str) -> None:
        self.findings.append(Finding(check, detail))

    def lines(self) -> list[str]:
        head = f"{self.app_id}: {'certified' if self.ok else 'NOT certified'}"
        return [head, *(f"  - {f.check}: {f.detail}" for f in self.findings)]


def certify_manifest(path: Path, root: Path = REPO) -> Report:
    """The static part, for one manifest file."""
    report = Report(path.stem)
    try:
        manifest = load_manifest(path)
    except ManifestError as error:
        report.fail("manifest", str(error))
        return report
    report.checked.append("manifest")
    _check_review(manifest, report)
    _check_tools(manifest, report, root)
    return report


UNREVIEWED_DIGEST = "sha256:" + "0" * 64


def _check_review(manifest: AdapterManifest, report: Report) -> None:
    """A draft's placeholders (tools/new_adapter.py) never pass."""
    report.checked.append("review")
    if manifest.license == "UNREVIEWED":
        report.fail("license", "the licence has not been reviewed")
    if manifest.source.host is None or manifest.source.host.endswith(".invalid"):
        report.fail("source", "the official source repository is not filled in")
    if manifest.runtime.image_digest == UNREVIEWED_DIGEST:
        report.fail("image_digest", "no pinned image digest yet")


def _check_tools(manifest: AdapterManifest, report: Report, root: Path) -> None:
    from pel_core.catalog import all_groups
    from pel_core.forecast import CAPABILITY_APPS
    from pel_core.gateway.job_tools import JOB_POLICY_NAMES
    from pel_core.jobs.pools import JOB_CAPABILITIES, load_pools
    from pel_core.jobs.worker import JOB_MEMORY_MIB
    from pel_core.sandbox.adapter_executor import APPS
    from pel_core.sandbox.isolated_adapter import STEP_LIMITS

    groups, _, _ = all_groups(root)
    tools = {d.name: d for _, _, definitions in groups for d in definitions}
    pools = load_pools(root / "pools/worker_pools_v1.toml", JOB_CAPABILITIES)
    with (root / "policies/private_writes_v1.toml").open("rb") as handle:
        writes = set(tomllib.load(handle)["capabilities"])
    confined = manifest.runtime.type != "mock"
    report.checked += ["tools", "release", "registration"]
    if confined and manifest.id not in STEP_LIMITS:
        report.fail("step_limits", "no confined-step limits for this application")
    if confined and manifest.id not in APPS:
        report.fail("step_permission", "the confined step does not know this application")
    for binding in manifest.capabilities:
        definition = tools.get(binding.name)
        if definition is None:
            report.fail("tool", f"{binding.name} is not a registered tool")
            continue
        undeclared = set(definition.release_formats) - set(manifest.data.release)
        if undeclared:
            names = ", ".join(sorted(f.value for f in undeclared))
            report.fail("release", f"{binding.name} releases {names}, not declared in [data]")
        jobs = sorted(j for j in JOB_CAPABILITIES if JOB_POLICY_NAMES.get(j, j) == binding.name)
        if jobs and binding.name not in writes:
            report.fail("write_permit", f"{binding.name} is not in private_writes_v1")
        for job in jobs:
            if job not in pools.capabilities:
                report.fail("pool_file", f"{job} is not in pools/worker_pools_v1.toml")
            if job not in JOB_MEMORY_MIB:
                report.fail("memory_budget", f"{job} has no JOB_MEMORY_MIB entry")
            if job not in CAPABILITY_APPS:
                report.fail("forecast_app", f"{job} has no forecast.CAPABILITY_APPS entry")
            if confined and job not in APPS.get(manifest.id, (0, frozenset()))[1]:
                report.fail("step_permission", f"{job} may not use {manifest.id} in a step")


def certify_adapter(make: Callable[[], ApplicationAdapter], cancel_operation: str | None = None,
                    cancel_parameters: dict[str, object] | None = None) -> Report:  # fmt: skip
    """The dynamic part: lifecycle, refusals and (optionally) cancellation of a running call."""
    adapter = make()
    manifest = adapter.manifest()
    report = Report(manifest.id)
    report.checked += ["compatibility", "lifecycle", "refusals"]
    if not adapter.check_compatibility().compatible:
        report.fail("compatibility", "the adapter reports itself incompatible here")
        return report
    operation = manifest.capabilities[0].operation
    try:
        adapter.execute(operation, {}, TEST_GRANT)
        report.fail("refusals", "ran while stopped")
    except AdapterRefused:
        pass
    adapter.start()
    adapter.start()
    if not adapter.health().healthy:
        report.fail("lifecycle", "not healthy after start")
    probes: tuple[tuple[str, dict[str, object], SignedGrant | None, str], ...] = (
        (operation, {}, None, "ran without a grant"),
        ("shell.exec", {"cmd": "id"}, TEST_GRANT, "ran an unknown operation"),
    )
    for probe_operation, parameters, grant, why in probes:
        try:
            adapter.execute(probe_operation, parameters, grant)
            report.fail("refusals", why)
        except AdapterRefused:
            pass
    if cancel_operation is not None:
        report.checked.append("cancellation")
        _check_cancel(adapter, cancel_operation, cancel_parameters or {}, report)
    adapter.stop()
    adapter.stop()
    if adapter.health().healthy:
        report.fail("lifecycle", "still healthy after stop")
    return report


def _check_cancel(adapter: ApplicationAdapter, operation: str, parameters: dict[str, object],
                  report: Report) -> None:  # fmt: skip
    cancel = threading.Event()
    outcome: list[str] = []

    def call() -> None:
        try:
            adapter.execute(operation, parameters, TEST_GRANT, should_cancel=cancel.is_set)
            outcome.append("finished")
        except AdapterCanceled:
            outcome.append("canceled")
        except AdapterRefused as refused:
            outcome.append(f"refused:{refused}")

    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    time.sleep(0.2)
    cancel.set()
    thread.join(timeout=10)
    if thread.is_alive() or outcome != ["canceled"]:
        report.fail("cancellation", f"not stopped within 10 s ({outcome or ['still running']})")
