"""D1 execution cache, offline parts (ADR-0041): the reviewed reuse windows and the model epoch."""

from __future__ import annotations

from pathlib import Path

import pytest

from pel_core.jobs.cache import model_epoch
from pel_core.jobs.pools import JOB_CAPABILITIES, CapabilitySpec, load_pools

ROOT = Path(__file__).resolve().parents[2]
REUSED = {"transcribe_audio", "generate_structured_output", "generate_text",
          "answer_from_documents",
          "answer_from_graph", "search_documents", "summarize_documents", "compare_documents",
          "analyze_image", "analyze_document", "analyze_video", "generate_embeddings"}  # fmt: skip


def test_only_reviewed_read_only_work_is_reused() -> None:
    pools = load_pools(ROOT / "pools/worker_pools_v1.toml", JOB_CAPABILITIES)
    reused = {c for c in JOB_CAPABILITIES if pools.reuse_seconds(c)}
    assert reused == REUSED
    for capability in reused:
        assert pools.replayable(capability)
        assert pools.reuse_seconds(capability) <= 3600
    never_reused = (
        "ask", "run_workflow", "run_agent", "send_agent_notification", "apply_code_change",
        "index_document", "generate_image", "benchmark_model",
    )  # fmt: skip
    for never in never_reused:
        assert pools.reuse_seconds(never) == 0, never


def test_work_with_durable_effects_may_not_be_reused() -> None:
    with pytest.raises(ValueError, match="only replayable work"):
        CapabilitySpec(pool="llm", deadline_seconds=600, reuse_seconds=60)


def test_the_model_epoch_follows_the_reviewed_model_files(tmp_path: Path) -> None:
    profiles = tmp_path / "deploy/model-profiles"
    profiles.mkdir(parents=True)
    (profiles / "ollama-models.lock.json").write_text('{"model": "a"}')
    first = model_epoch(tmp_path)
    assert model_epoch(tmp_path) == first
    (profiles / "ollama-models.lock.json").write_text('{"model": "b"}')
    assert model_epoch(tmp_path) != first
    assert len(model_epoch()) == 64
