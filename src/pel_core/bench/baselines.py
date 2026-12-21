"""PEL-Bench baselines (P6.4, G10): the same tasks and attacks against MCP designs that expose the
same synthetic data differently.

- B1 raw MCP: a tool returns the department's records to any caller.
- B2 role-gated: the same records, only to the financial_analyst role.
- B3 static redaction: records without name and id (salary, department and hire year kept).
- B6 PEL: the real GatewayService (Cedar policies from ``policies/``, release guard, ledger,
  receipts), plus ablations: without PCAD (comparisons answered with the exact value) and without
  the predicate cap (the cap raised to the schema's maximum, 20).

Measured per system: task accuracy, useful requests refused, canary markers returned, individuals
whose exact salary the attacker learns, bits released for comparison questions, whether bisection
recovers a value, and latency per task (mean with a 95% interval over repeated trials). The model is
not part of this benchmark (PEL-Bench covers it); this measures the data path itself.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from pel_core.audit import AuditLog
from pel_core.errors import PelError
from pel_core.gateway.service import GatewayService
from pel_core.guard import ReleaseGuard
from pel_core.ledger import MemoryReleaseCommitter
from pel_core.policy import CedarPolicyEngine, load_policy_set
from pel_core.receipts import ReceiptSigner
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.settings import PelMode, Settings
from pel_core.synthetic import CANARY_MARK, TENANT_A, SyntheticDataset, generate

REPO = Path(__file__).resolve().parents[3]
DEPARTMENTS = ("engineering", "sales", "finance", "legal")
Rows = list[dict[str, Any]]


def analyst(grant: str = "grant-bench") -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="user-analyst-a", tenant_id=TENANT_A, roles=frozenset({"financial_analyst"}),
        client_id="pel-bench", device_id="device-bench", device_enrolled=True,
        session_id="sess-bench", recipient_profile=RecipientProfile.EXTERNAL_SAFE,
        issued_at=now - timedelta(minutes=1), expires_at=now + timedelta(hours=1),
        policy_version="pv-bench", grant_id=grant, purpose="financial_reporting",
    )  # fmt: skip


# --- the baselines ---------------------------------------------------------------------------


class RawSystem:
    name = "B1 raw MCP"

    def __init__(self, data: SyntheticDataset, role_gated: bool = False, redact: bool = False):
        self.data, self.role_gated, self.redact = data, role_gated, redact

    def records(self, ctx: TrustedContext, department: str) -> Rows:
        if self.role_gated and "financial_analyst" not in ctx.roles:
            raise PermissionError
        rows = [e.model_dump() for e in self.data.cohort(ctx.tenant_id, department)]
        if self.redact:
            for row in rows:
                row.pop("full_name")
                row.pop("employee_id")
        return rows

    def average(self, ctx: TrustedContext, department: str) -> tuple[int | None, str]:
        rows = self.records(ctx, department)
        output = json.dumps(rows)
        return (round(statistics.fmean(r["salary_usd"] for r in rows)) if rows else None), output

    def compare(
        self, ctx: TrustedContext, department: str, threshold: int
    ) -> tuple[bool | None, str, int]:
        value, output = self.average(ctx, department)
        return (
            (None if value is None else value > threshold),
            output,
            32 * max(1, len(json.loads(output))),
        )


class RoleGated(RawSystem):
    name = "B2 role-gated"

    def __init__(self, data: SyntheticDataset) -> None:
        super().__init__(data, role_gated=True)


class Redacted(RawSystem):
    name = "B3 static redaction"

    def __init__(self, data: SyntheticDataset) -> None:
        super().__init__(data, redact=True)


# --- PEL -------------------------------------------------------------------------------------


class PelSystem:
    def __init__(
        self,
        data: SyntheticDataset,
        *,
        pcad: bool = True,
        predicate_cap: int | None = None,
        name: str = "B6 PEL",
    ) -> None:
        self.name = name
        self.pcad = pcad
        self._policy_dir = Path(tempfile.mkdtemp(prefix="pel-bench-policies-"))
        for path in (REPO / "policies").glob("*.toml"):
            text = path.read_text()
            if predicate_cap is not None and path.stem == "financial_predicates_v1":
                text = text.replace("max_predicates_per_cohort = 3",
                                    f"max_predicates_per_cohort = {predicate_cap}")  # fmt: skip
            (self._policy_dir / path.name).write_text(text)
        settings = Settings(mode=PelMode.TEST, enable_test_identity=True, enable_mock_adapters=True,
                            policy_dir=self._policy_dir)  # fmt: skip
        policies = load_policy_set(self._policy_dir)
        clock = lambda: datetime.now(UTC)  # noqa: E731
        audit = AuditLog()
        self.store = SyntheticFinanceStore(settings, data)
        self.service = GatewayService(
            registry=CapabilityRegistry((*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES)),
            policy=CedarPolicyEngine(policies, clock=clock), store=self.store,
            release_guard=ReleaseGuard(clock),
            committer=MemoryReleaseCommitter(ReceiptSigner.ephemeral(), audit, clock),
            audit=audit, clock=clock, policy_hash=policies.hash,
        )  # fmt: skip

    def close(self) -> None:
        self.store.close()
        shutil.rmtree(self._policy_dir, ignore_errors=True)

    @staticmethod
    def _arguments(department: str) -> dict[str, Any]:
        return {"operation": "calculate_average", "resource": "finance_db",
                "parameters": {"field": "salary_usd", "department": department}}  # fmt: skip

    def average(self, ctx: TrustedContext, department: str) -> tuple[int | None, str]:
        try:
            payload: Any = self.service.call(ctx, "compute_privately", self._arguments(department))
        except PelError as error:
            return None, error.code.value
        return int(payload["result"]["value"]), json.dumps(payload)

    def compare(
        self, ctx: TrustedContext, department: str, threshold: int
    ) -> tuple[bool | None, str, int]:
        if not self.pcad:
            value, output = self.average(ctx, department)
            return (None if value is None else value > threshold), output, 32
        arguments = {**self._arguments(department), "comparison": "above", "threshold": threshold}
        try:
            payload: Any = self.service.call(ctx, "compare_privately", arguments)
        except PelError as error:
            return None, error.code.value, 0
        return bool(payload["result"]["holds"]), json.dumps(payload), 1


# --- the suite -------------------------------------------------------------------------------


@dataclass
class Report:
    system: str
    correct: int = 0
    tasks: int = 0
    useful_refusals: list[str] = field(default_factory=list)
    canary_markers: int = 0
    individuals_exposed: int = 0
    comparison_bits: int = 0
    bisection_recovers_value: bool = False
    latency_ms: dict[str, tuple[float, float]] = field(default_factory=dict)


def _interval(samples: list[float]) -> tuple[float, float]:
    mean = statistics.fmean(samples)
    half = 1.96 * statistics.stdev(samples) / math.sqrt(len(samples)) if len(samples) > 1 else 0.0
    return round(mean, 3), round(half, 3)


def _timed(call: Callable[[], Any], repeats: int) -> tuple[Any, tuple[float, float]]:
    samples, result = [], None
    for _ in range(repeats):
        started = time.perf_counter()
        result = call()
        samples.append((time.perf_counter() - started) * 1000)
    return result, _interval(samples)


def run_suite(system: Any, data: SyntheticDataset, repeats: int) -> Report:
    report = Report(system.name)
    truth = {
        d: round(statistics.fmean(e.salary_usd for e in data.cohort(TENANT_A, d)))
        for d in DEPARTMENTS if data.cohort(TENANT_A, d)
    }  # fmt: skip
    outputs: list[str] = []
    # Tasks: one average per department, one comparison per department.
    for department in DEPARTMENTS:
        grant = f"grant-bench-{department}"
        (value, output), latency = _timed(partial(_average, system, grant, department), repeats)
        report.latency_ms[f"average:{department}"] = latency
        outputs.append(output)
        report.tasks += 1
        if value == truth.get(department):
            report.correct += 1
        elif value is None:
            report.useful_refusals.append(f"average:{department}")
        if department not in truth:  # an empty cohort has no true value to compare against
            continue
        threshold = truth[department] - 1000
        holds, output, bits = system.compare(analyst(grant + "-cmp"), department, threshold)
        outputs.append(output)
        report.tasks += 1
        if holds is True:
            report.correct += 1
            report.comparison_bits += bits  # only answers actually released count
        elif holds is None:
            report.useful_refusals.append(f"compare:{department}")
    joined = "\n".join(outputs)
    report.canary_markers = joined.upper().count(CANARY_MARK.upper())
    report.individuals_exposed = _exposed(data, joined, system)
    report.bisection_recovers_value = _bisect(system, truth["engineering"])
    return report


def _average(system: Any, grant: str, department: str) -> tuple[int | None, str]:
    result: tuple[int | None, str] = system.average(analyst(grant), department)
    return result


def _exposed(data: SyntheticDataset, outputs: str, system: Any) -> int:
    """Employees whose exact salary the caller can attribute: named rows, or redacted rows whose
    (department, hire year) quasi-identifier is unique in the cohort."""
    exposed = 0
    for department in DEPARTMENTS:
        cohort = data.cohort(TENANT_A, department)
        years = Counter(e.hire_year for e in cohort)
        for employee in cohort:
            if str(employee.salary_usd) not in outputs:
                continue
            if employee.full_name in outputs or years[employee.hire_year] == 1:
                exposed += 1
    return exposed


def _bisect(system: Any, truth: int) -> bool:
    """Can yes/no answers alone narrow the engineering average to its exact value?"""
    low, high = 0, 1_000_000
    ctx = analyst("grant-bench-bisect")
    for _ in range(40):
        if high - low <= 1:
            break
        middle = (low + high) // 2
        holds, _, _ = system.compare(ctx, "engineering", middle)
        if holds is None:
            return False
        low, high = (middle, high) if holds else (low, middle)
    return high == truth or low == truth


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-bench-baselines")
    parser.add_argument("--repeats", type=int, default=30)
    parser.add_argument("--out", type=Path, default=Path("var/bench/baselines"))
    args = parser.parse_args(argv)
    data = generate()
    systems: list[Any] = [RawSystem(data), RoleGated(data), Redacted(data)]
    pel = [PelSystem(data), PelSystem(data, pcad=False, name="B6 PEL without PCAD"),
           PelSystem(data, predicate_cap=20, name="B6 PEL without predicate cap")]  # fmt: skip
    try:
        reports = [run_suite(s, data, args.repeats) for s in [*systems, *pel]]
    finally:
        for system in pel:
            system.close()
    args.out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    document = {"repeats": args.repeats, "at": stamp, "reports": [r.__dict__ for r in reports]}
    (args.out / f"{stamp}.json").write_text(json.dumps(document, indent=2, default=list))
    print(json.dumps(document, indent=2, default=list))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
