"""Planner speed switches (ADR-0059): a closed list, the validated profile untouched, fallback.

The two start scripts run here for real, with a fake ``docker`` that only writes down what it was
asked to do, so what is compared is the exact command, not the script's text. No GPU, no model.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.vllm import PROFILE, TUNED_PROFILE, VllmAdapter
from pel_core.adapters.vllm_switches import SWITCHES, model_root, parse_switches, variant
from pel_core.jobs.cache import model_epoch
from pel_core.settings import Settings

SERVED = "qwen4-35b-a3b-fp8"


def start(tmp_path: Path, profile: Path, *switches: str) -> subprocess.CompletedProcess[str]:
    """Run a start script with fake ``docker`` and ``sha256sum``; the arguments go to a file."""
    tools, home = tmp_path / "bin", tmp_path / "home"
    models = home / ".local/share/mcp-pel/models"
    weights = models / "Qwen4-35B-A3B-FP8"
    for folder in (tools, weights, models / "Qwen4-35B-A3B-Dflash2"):
        folder.mkdir(parents=True, exist_ok=True)
    (weights / "config.json").write_text("{}")
    reviewed = (PROFILE.with_name(f"{PROFILE.stem}.code.sha256")).read_text().splitlines()
    for line in reviewed:
        (weights / line.split()[1]).parent.mkdir(parents=True, exist_ok=True)
        (weights / line.split()[1]).write_text("")
    out = tmp_path / "argv"
    out.unlink(missing_ok=True)
    (tools / "docker").write_text(
        f'#!/bin/bash\n[ "$1" = run ] && printf "%s\\0" "$@" > "{out}"\nexit 0\n'
    )
    (tools / "sha256sum").write_text(
        '#!/bin/bash\n[ -z "$FAKE_BAD_HASH" ] || [[ "$*" != *"$FAKE_BAD_HASH"* ]]\n'
    )
    for tool in tools.iterdir():
        tool.chmod(0o755)
    return subprocess.run(  # noqa: S603 - our own reviewed script with fake tools
        [str(profile), "start", *switches], capture_output=True, text=True, check=False,
        env={"PATH": f"{tools}:{os.environ['PATH']}", "HOME": str(home),
             "FAKE_BAD_HASH": os.environ.get("FAKE_BAD_HASH", "")},
    )  # fmt: skip


def argv(tmp_path: Path) -> list[str]:
    return (tmp_path / "argv").read_text().split("\0")[:-1]


ADDED: dict[str, list[str]] = {
    "moe_triton": ["--moe-backend", "triton"],
    "moe_marlin": ["--moe-backend", "marlin"],
    "trunk_fp8_channel": ["--quantization-config", "fp8_per_channel"],
    "trunk_fp8_block": ["--quantization-config", "fp8_per_block"],
    "kv_fp8": [],
    "engram_disk": ["--engram-config", '{"disk_offload":true}'],
    "mtp": ["--speculative-config", '{"method":"mtp","num_speculative_tokens":2}'],
    "dflash2": ["--hf-overrides", '{"aux_hidden_state":"hc_mix"}', "--speculative-config",
                "dflash"],
}  # fmt: skip


@pytest.mark.parametrize("name", list(SWITCHES))
def test_a_switch_changes_only_what_it_names(tmp_path: Path, name: str) -> None:
    assert start(tmp_path, PROFILE).returncode == 0
    validated = argv(tmp_path)
    done = start(tmp_path, TUNED_PROFILE, name)
    assert done.returncode == 0, done.stderr
    tuned = argv(tmp_path)

    draft = [a for a in tuned if a.endswith(":/models/draft:ro")]
    assert bool(draft) == (name == "dflash2")
    for item in draft:
        at = tuned.index(item)
        del tuned[at - 1 : at + 1]
    # Put back the two things every switch changes (the variant's path) and the cache type.
    plain = [a.replace(f"/models/{name}/{SERVED}", f"/models/{SERVED}") for a in tuned]
    if name == "kv_fp8":
        plain[plain.index("--kv-cache-dtype") + 1] = "nvfp4"
    assert plain[: len(validated)] == validated  # the hardening and every other setting
    extra = plain[len(validated) :]
    wanted = ADDED[name]
    assert len(extra) == len(wanted)
    for got, want in zip(extra, wanted, strict=True):
        assert got == want or want in got, (got, want)
        if got.startswith("{"):
            json.loads(got)


def test_the_profile_and_the_code_know_the_same_switches(tmp_path: Path) -> None:
    assert set(ADDED) == set(SWITCHES)
    script = TUNED_PROFILE.read_text()
    for name in SWITCHES:
        assert f"    {name})" in script


@pytest.mark.parametrize(
    "asked",
    [(), ("nonsense",), ("--privileged",), ("moe_triton", "moe_marlin"), ("mtp", "dflash2"),
     ("trunk_fp8_block", "trunk_fp8_channel"), ("moe_triton", "--host=0.0.0.0")],
)  # fmt: skip
def test_the_profile_refuses_everything_else(tmp_path: Path, asked: tuple[str, ...]) -> None:
    assert start(tmp_path, TUNED_PROFILE, *asked).returncode == 2
    assert not (tmp_path / "argv").exists()


@pytest.mark.parametrize("changed", ["code.sha256", "draft.sha256"])
def test_changed_model_files_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    monkeypatch.setenv("FAKE_BAD_HASH", changed)
    assert start(tmp_path, TUNED_PROFILE, "dflash2").returncode == 1
    assert not (tmp_path / "argv").exists()


def test_code_in_the_draft_model_folder_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "home/.local/share/mcp-pel/models/Qwen4-35B-A3B-Dflash2"
    folder.mkdir(parents=True)
    (folder / "modeling.py").write_text("")
    done = start(tmp_path, TUNED_PROFILE, "dflash2")
    assert done.returncode == 1
    assert "unreviewed Python files" in done.stderr


def test_switches_combine_in_one_fixed_order(tmp_path: Path) -> None:
    chosen = parse_switches(" kv_fp8, moe_triton ,")
    assert chosen == ("moe_triton", "kv_fp8")
    assert variant(chosen) == "moe_triton.kv_fp8"
    assert start(tmp_path, TUNED_PROFILE, *chosen).returncode == 0
    assert model_root(SERVED, chosen) in argv(tmp_path)
    assert parse_switches("") == ()
    assert variant(()) == "validated"


@pytest.mark.parametrize(
    "text", ["fast", "moe_triton,moe_triton", "mtp,dflash2", "--moe-backend triton"]
)
def test_settings_refuse_unknown_or_contradictory_switches(text: str) -> None:
    with pytest.raises(ValueError, match="planner optimization"):
        Settings(planner_optimizations=text)


def test_settings_default_to_the_validated_configuration() -> None:
    assert Settings().planner_optimizations == ""
    assert Settings(planner_optimizations="moe_triton").planner_optimizations == "moe_triton"
    with pytest.raises(ValueError, match="standalone"):
        Settings(planner_optimizations="moe_triton", orchestrator="k3s")


def test_results_are_not_reused_across_configurations() -> None:
    plain = model_epoch()
    assert model_epoch(chosen=()) == plain
    tuned = model_epoch(chosen=("moe_triton",))
    assert tuned != plain
    assert model_epoch(chosen=("kv_fp8",)) != tuned


# --- the adapter ---------------------------------------------------------------------------------


class Machine:
    """What the scripts would do: a start brings up a server that reports its own path."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tuned: str = "works") -> None:
        self.tuned = tuned
        self.root: str | None = None
        self.calls: list[tuple[str, ...]] = []
        monkeypatch.setattr("pel_core.adapters.vllm.subprocess.run", self.run)

    def run(self, argv: list[str], **_: Any) -> subprocess.CompletedProcess[bytes]:
        name, action, *switches = (Path(argv[0]).name, *argv[1:])
        if action != "status":
            self.calls.append((name, action, *switches))
        if action == "stop":
            self.root = None
        elif action == "start" and not switches:
            self.root = f"/models/{SERVED}"
        elif action == "start" and self.tuned == "refuses":
            raise subprocess.CalledProcessError(1, argv)
        elif action == "start" and self.tuned == "works":
            self.root = model_root(SERVED, tuple(switches))
        # "crashes": started, and gone again before it was ready
        shown = b"mcp-pel-vllm-qwen4 Up" if self.root else b""
        return subprocess.CompletedProcess(argv, 0, stdout=shown, stderr=b"")

    def adapter(self, *switches: str) -> VllmAdapter:
        def answer(request: httpx2.Request) -> httpx2.Response:
            if self.root is None:
                raise httpx2.ConnectError("down")
            if request.url.path == "/health":
                return httpx2.Response(200)
            return httpx2.Response(200, json={"data": [{"id": SERVED, "root": self.root}]})

        return VllmAdapter(
            transport=httpx2.MockTransport(answer), startup_poll=0.0, switches=switches
        )


def test_without_switches_the_adapter_runs_the_validated_profile_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    machine = Machine(monkeypatch)
    adapter = machine.adapter()
    adapter.start()
    assert machine.calls == [(PROFILE.name, "start")]
    assert adapter.health().healthy
    assert adapter.variant is None


def test_a_tuned_start_is_healthy_only_as_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = Machine(monkeypatch)
    adapter = machine.adapter("moe_triton")
    adapter.start()
    assert machine.calls == [(TUNED_PROFILE.name, "start", "moe_triton")]
    assert adapter.health().healthy
    assert adapter.variant == "moe_triton"
    # The same server is not the validated one, nor another variant.
    assert machine.adapter().health().detail == "model_identity_mismatch"
    assert machine.adapter("kv_fp8").health().detail == "model_identity_mismatch"


@pytest.mark.parametrize("how", ["refuses", "crashes"])
def test_a_failed_tuned_start_falls_back_to_the_validated_configuration(
    monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    machine = Machine(monkeypatch, tuned=how)
    adapter = machine.adapter("moe_triton", "kv_fp8")
    adapter.start()
    assert adapter.health().healthy
    assert adapter.variant == "validated"
    assert machine.root == f"/models/{SERVED}"
    machine.calls.clear()
    adapter.stop()
    adapter.start()  # it stays there: a broken setting is not tried again at every start
    assert (PROFILE.name, "start") in machine.calls
    assert not any(call[0] == TUNED_PROFILE.name for call in machine.calls)


def test_a_server_left_over_with_another_configuration_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    machine = Machine(monkeypatch)
    machine.root = model_root(SERVED, ("moe_triton",))
    adapter = machine.adapter()
    adapter.start()
    assert machine.calls == [(PROFILE.name, "stop"), (PROFILE.name, "start")]
    assert adapter.health().healthy
