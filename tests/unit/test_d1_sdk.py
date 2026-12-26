"""D1 adapter SDK (ADR-0040): declarations, certification, scaffold and helpers.

Before the SDK, a manifest said nothing about the data an application may receive or how its
results may leave, secrets had no declared form, and a job tool missing from one of its eight
registration places was noticed only by an unrelated test or a refusal at start.
"""

from __future__ import annotations

import importlib.util
import sys
import threading
import time
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.mock import MockAdapter
from pel_core.jobs.grants import SignedGrant
from pel_core.schemas import Contract
from pel_core.sdk import (
    AdapterCanceled,
    AdapterManifest,
    AdapterRefused,
    CompatibilityReport,
    HealthStatus,
    RunResult,
    bounded_json,
    certify_adapter,
    certify_manifest,
    check_cancel,
    load_manifest,
    loopback_url,
    parse,
    require_grant,
)

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = sorted((ROOT / "adapters/manifests").glob("*.toml"))


def _load_tool(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _mock_data() -> dict[str, Any]:
    with (ROOT / "adapters/manifests/mock-app.toml").open("rb") as handle:
        return tomllib.load(handle)


# --- certification of what exists -----------------------------------------------------------


@pytest.mark.parametrize("path", MANIFESTS, ids=lambda p: p.stem)
def test_every_reviewed_manifest_is_certified(path: Path) -> None:
    report = certify_manifest(path, ROOT)
    assert report.ok, report.lines()
    assert {"manifest", "review", "tools", "release", "registration"} <= set(report.checked)


def test_every_application_declares_l2_at_most_and_the_mock_l0() -> None:
    labels = {p.stem: load_manifest(p).data.max_input_label for p in MANIFESTS}
    assert labels.pop("mock-app") == "L0"
    assert set(labels.values()) == {"L2"}


def test_the_mock_adapter_passes_the_dynamic_checks() -> None:
    report = certify_adapter(MockAdapter)
    assert report.ok, report.lines()


# --- what certification catches ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"data": {"max_input_label": "L3", "release": ["summary"]}}, "above L2"),
        ({"data": {"max_input_label": "L2", "release": []}}, "no release format"),
        ({"data": {"max_input_label": "L2", "release": ["summary"], "outputs": "public"}},
         "outputs must inherit"),
        ({"secrets": [{"name": "/home/echomind/.ssh/id_rsa", "purpose": "a path"}]}, "a path"),
        ({"secrets": [{"name": "token", "purpose": "x", "value": "abc"}]}, "a value"),
        ({"settings": [{"name": "HOME", "purpose": "not ours"}]}, "not a PEL_ setting"),
    ],
)  # fmt: skip
def test_unsafe_declarations_are_refused(change: dict[str, Any], why: str) -> None:
    with pytest.raises(ValueError, match="validation error"):
        AdapterManifest.model_validate({**_mock_data(), **change})


def test_a_manifest_without_data_handling_is_refused() -> None:
    data = _mock_data()
    del data["data"]
    with pytest.raises(ValueError, match="validation error"):
        AdapterManifest.model_validate(data)


def _write(tmp_path: Path, data: dict[str, Any], name: str = "mock-app") -> Path:
    lines: list[str] = []

    def value(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, str):
            return '"' + v + '"'
        if isinstance(v, list):
            return "[" + ", ".join(value(x) for x in v) + "]"
        return str(v)

    for key, item in data.items():
        if not isinstance(item, dict | list):
            lines.append(f"{key} = {value(item)}")
    for key, item in data.items():
        if isinstance(item, dict):
            lines.append(f"[{key}]")
            lines += [f"{k} = {value(v)}" for k, v in item.items()]
        elif isinstance(item, list) and item and isinstance(item[0], dict):
            for entry in item:
                lines.append(f"[[{key}]]")
                lines += [f"{k} = {value(v)}" for k, v in entry.items()]
    path = tmp_path / f"{name}.toml"
    path.write_text("\n".join(lines) + "\n")
    return path


def test_an_undeclared_release_format_and_an_unknown_tool_are_named(tmp_path: Path) -> None:
    data = _mock_data()
    data["data"]["release"] = ["aggregate"]
    data["capabilities"].append({"name": "made_up_tool", "operation": "mock.other"})
    report = certify_manifest(_write(tmp_path, data), ROOT)
    checks = {f.check for f in report.findings}
    assert {"release", "tool"} <= checks, report.lines()


def test_a_missing_registration_place_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    from pel_core.jobs import worker

    budgets = dict(worker.JOB_MEMORY_MIB)
    budgets.pop("generate_video")
    monkeypatch.setattr(worker, "JOB_MEMORY_MIB", budgets)
    report = certify_manifest(ROOT / "adapters/manifests/comfyui.toml", ROOT)
    assert [f.check for f in report.findings] == ["memory_budget"], report.lines()
    assert "generate_video" in report.findings[0].detail


# --- the dynamic checks catch a bad adapter --------------------------------------------------


class _Fake:
    """An adapter whose faults are chosen by the test."""

    def __init__(self, *, ignores_grant: bool = False, ignores_cancel: bool = False) -> None:
        self._manifest = MockAdapter().manifest()
        self.running = False
        self.ignores_grant = ignores_grant
        self.ignores_cancel = ignores_cancel

    def manifest(self) -> AdapterManifest:
        return self._manifest

    def check_compatibility(self) -> CompatibilityReport:
        return CompatibilityReport(compatible=True)

    def start(self) -> None:
        self.running = True

    def health(self) -> HealthStatus:
        return HealthStatus(healthy=self.running, detail="ok" if self.running else "not_running")

    def stop(self) -> None:
        self.running = False

    def execute(self, operation: str, parameters: Mapping[str, Any], grant: SignedGrant | None,
                *, should_cancel: Callable[[], bool] = lambda: False) -> RunResult:  # fmt: skip
        if not self.ignores_grant:
            require_grant(grant)
        if not self.running or operation != self._manifest.capabilities[0].operation:
            raise AdapterRefused("refused")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if not self.ignores_cancel:
                check_cancel(should_cancel)
            time.sleep(0.02)
        return RunResult(output={"value": 1})


def test_cancellation_is_checked_and_an_adapter_that_ignores_it_fails() -> None:
    operation = MockAdapter().manifest().capabilities[0].operation
    good = certify_adapter(_Fake, cancel_operation=operation)
    assert good.ok, good.lines()
    assert "cancellation" in good.checked
    bad = certify_adapter(lambda: _Fake(ignores_cancel=True), cancel_operation=operation)
    assert [f.check for f in bad.findings] == ["cancellation"]


def test_an_adapter_that_runs_without_a_grant_fails() -> None:
    report = certify_adapter(lambda: _Fake(ignores_grant=True))
    assert any(f.detail == "ran without a grant" for f in report.findings), report.lines()


# --- the scaffold ----------------------------------------------------------------------------


def test_the_scaffold_writes_a_draft_that_names_its_own_gaps(tmp_path: Path) -> None:
    new_adapter = _load_tool("new_adapter")
    target = new_adapter.write_draft("demo-app", "generate_text", 18080, tmp_path)
    assert sorted(p.name for p in target.iterdir()) == [
        "adapter.py", "demo-app.toml", "test_adapter.py"]  # fmt: skip
    manifest = load_manifest(target / "demo-app.toml")
    assert manifest.support.value == "proposed"
    assert not manifest.resources.measured
    compile((target / "adapter.py").read_text(), "adapter.py", "exec")
    report = certify_manifest(target / "demo-app.toml", ROOT)
    checks = {f.check for f in report.findings}
    assert {"license", "source", "image_digest", "step_limits", "step_permission"} <= checks
    with pytest.raises(FileExistsError):
        new_adapter.write_draft("demo-app", "generate_text", 18080, tmp_path)
    for bad in (("Demo", "generate_text", 18080), ("demo", "x;rm", 18080), ("demo", "ask", 80)):
        with pytest.raises(ValueError):  # noqa: PT011 — three different refusals
            new_adapter.write_draft(*bad, tmp_path)


def test_the_gateway_never_reads_drafts() -> None:
    """No string in MCP-PEL's code (docstrings aside) names the drafts folder."""
    import ast

    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text())
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and id(node) not in docstrings):  # fmt: skip
                assert "drafts" not in node.value, path.relative_to(ROOT)


def test_the_certify_command_passes_on_the_reviewed_manifests(
    capsys: pytest.CaptureFixture[str],
) -> None:
    certify = _load_tool("certify_adapter")
    assert certify.main([]) == 0
    assert capsys.readouterr().out.count(": certified") == len(MANIFESTS)


# --- helpers ---------------------------------------------------------------------------------


def test_helpers_refuse_what_the_reviewed_adapters_refuse() -> None:
    class Params(Contract):
        prompt: str

    with pytest.raises(AdapterRefused, match="no_grant"):
        require_grant(None)
    with pytest.raises(AdapterRefused, match="invalid_parameters") as refused:
        parse(Params, {"prompt": 5, "extra": "do-not-echo"})
    assert "do-not-echo" not in str(refused.value)
    cancel = threading.Event()
    check_cancel(cancel.is_set)
    cancel.set()
    with pytest.raises(AdapterCanceled):
        check_cancel(cancel.is_set)
    assert loopback_url("http://127.0.0.1:18080") == "http://127.0.0.1:18080"
    for url in ("http://localhost:18080", "https://127.0.0.1:18080", "http://10.0.0.5:80",
                "http://127.0.0.1:80", "http://127.0.0.1:18080/x"):  # fmt: skip
        with pytest.raises(ValueError, match=r"127\.0\.0\.1"):
            loopback_url(url)
    for response in (httpx2.Response(200, content=b"[1]"), httpx2.Response(500, json={}),
                     httpx2.Response(200, content=b"x" * (8 * 1024 * 1024 + 1)),
                     httpx2.Response(200, content=b"not json")):  # fmt: skip
        with pytest.raises(AdapterRefused, match="backend_error"):
            bounded_json(response)
    assert bounded_json(httpx2.Response(200, json={"text": "ok"})) == {"text": "ok"}
