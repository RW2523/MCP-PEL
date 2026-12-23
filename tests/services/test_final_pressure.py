"""E7 acceptance end to end: ``ask`` under resource pressure (final stabilization).

Real tokens, Cedar, the job system and the lifecycle. Ollama is a stand-in that needs far more
memory than this Spark has, so the lifecycle's own forecast says it cannot run; the planner is a
scripted vLLM stand-in. The planner is not offered the model tools, only told they cannot run,
and an ``unavailable_now`` plan ends in the fixed answer, with no model step called.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST as OLLAMA_MANIFEST
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import MANIFEST as VLLM_MANIFEST
from pel_core.adapters.vllm import VllmAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.jobs.ask import FIXED_ANSWERS
from pel_core.planner import Intent
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_e7_forecast import Ollama
from tests.services.test_p5_vision import LOCK
from tests.services.test_p45_ask import FakePlanner, ask

pytestmark = pytest.mark.services


@pytest.fixture
def pressured(
    real_settings: Settings, tmp_path: Path
) -> Iterator[tuple[LiveReal, FakePlanner, Ollama]]:
    planner, ollama = FakePlanner(), Ollama()
    vllm_manifest = load_manifest(VLLM_MANIFEST)
    small = vllm_manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    profile = tmp_path / "planner.sh"
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    for suffix in ("code.sha256", "config.sha256"):
        (tmp_path / f"planner.{suffix}").write_text("")
    (tmp_path / "weights").mkdir()
    (tmp_path / "weights" / "config.json").write_text("{}")
    planner_app = VllmAdapter(transport=httpx2.MockTransport(planner), profile=profile,
                              weights=tmp_path / "weights",
                              manifest=vllm_manifest.model_copy(update={"resources": small}))  # fmt: skip
    ollama_manifest = load_manifest(OLLAMA_MANIFEST)
    huge = ollama_manifest.resources.model_copy(update={"memory_gib": 4096.0,
                                                        "peak_memory_gib": 4096.0})  # fmt: skip
    text_app = OllamaAdapter(lock=LOCK, transport=httpx2.MockTransport(ollama),
                             profile=Path("/bin/true"),
                             manifest=ollama_manifest.model_copy(update={"resources": huge}))  # fmt: skip
    settings = real_settings.model_copy(update={"enable_local_inference": True})
    gateway = build_real_gateway(settings, adapters={"vllm-qwen4": planner_app, "ollama": text_app})
    for live in serve(gateway, real_settings):
        yield live, planner, ollama


def test_under_pressure_the_planner_is_told_and_the_answer_is_honest(
    pressured: tuple[LiveReal, FakePlanner, Ollama], tokens: Tokens
) -> None:
    live, planner, ollama = pressured
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "unavailable_now", "steps": []}]
    result = ask(live, token, "Please make this sentence more polite: 'send me the numbers now'.")
    assert result["intent"] == "unavailable_now"
    assert result["steps"] == []
    assert result["answer"] == FIXED_ANSWERS[Intent.UNAVAILABLE_NOW]
    seen = "\n".join(planner.seen_by_model)
    assert '"name": "generate_text"' not in seen  # not offered at all
    assert "cannot run on this Spark right now" in seen
    assert "generate_text" in seen.split("cannot run on this Spark right now")[1]
    assert ollama.chats == 0  # no model step was called


def test_under_pressure_a_feasible_aggregate_still_runs(
    pressured: tuple[LiveReal, FakePlanner, Ollama], tokens: Tokens
) -> None:
    live, planner, _ = pressured
    token = tokens.password("pel-test-runner", "analyst-a")
    step = {"capability": "compute_privately", "arguments": {
        "operation": "calculate_average", "resource": "finance_db",
        "parameters": {"field": "salary_usd", "department": "engineering"}}}  # fmt: skip
    planner.plans = [{"intent": "private_aggregate", "steps": [step]}]
    result = ask(live, token, "While the text model is busy: average salary in engineering?")
    assert result["steps"] == [{"capability": "compute_privately", "outcome": "succeeded"}]
    assert result["releases"]
