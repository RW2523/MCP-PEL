"""E2: the reviewed pool file loads, covers every job, and refuses anything ambiguous (ADR-0021)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pel_core.agents.runner import RUN_AGENT
from pel_core.automation.session import EXECUTE_BROWSER_TASK
from pel_core.coding.apply import APPLY_CODE_CHANGE
from pel_core.gateway.job_tools import MOCK_CAPABILITY
from pel_core.jobs.analysis import ANALYZE_DOCUMENT, GENERATE_EMBEDDINGS
from pel_core.jobs.ask import ASK
from pel_core.jobs.backends import BENCHMARK_MODEL, EVALUATE_MODEL
from pel_core.jobs.documents import ANSWER_FROM_DOCUMENTS, INDEX_DOCUMENT, SEARCH_DOCUMENTS
from pel_core.jobs.images import GENERATE_IMAGE
from pel_core.jobs.inference import GENERATE_TEXT
from pel_core.jobs.knowledge import ANSWER_FROM_GRAPH, BUILD_KNOWLEDGE_GRAPH
from pel_core.jobs.pools import JOB_CAPABILITIES, PoolConfig, PoolError, load_pools
from pel_core.jobs.reading import COMPARE_DOCUMENTS, SUMMARIZE_DOCUMENTS
from pel_core.jobs.recorded_video import ANALYZE_VIDEO, PROCESS_VIDEO
from pel_core.jobs.speech import GENERATE_AUDIO, TRANSCRIBE_AUDIO
from pel_core.jobs.structured import GENERATE_STRUCTURED
from pel_core.jobs.video import GENERATE_VIDEO, GENERATE_VIDEO_FROM_IMAGE
from pel_core.jobs.vision import ANALYZE_IMAGE
from pel_core.notifications import SEND_NOTIFICATION
from pel_core.registry.jobs import SUBMIT_MOCK_TASK
from pel_core.speech.live import VOICE_SESSION
from pel_core.vision.live import VISION_SESSION
from pel_core.workflows.engine import RUN_WORKFLOW

SHIPPED = Path("pools/worker_pools_v1.toml")


def test_the_job_list_is_every_handler_capability() -> None:
    assert {
        MOCK_CAPABILITY, GENERATE_TEXT, ASK, ANALYZE_IMAGE, GENERATE_IMAGE, INDEX_DOCUMENT,
        SEARCH_DOCUMENTS, ANSWER_FROM_DOCUMENTS, RUN_WORKFLOW, RUN_AGENT, APPLY_CODE_CHANGE,
        VISION_SESSION, SEND_NOTIFICATION, ANALYZE_DOCUMENT, GENERATE_EMBEDDINGS,
        BENCHMARK_MODEL, EVALUATE_MODEL, BUILD_KNOWLEDGE_GRAPH, ANSWER_FROM_GRAPH,
        GENERATE_STRUCTURED,
        GENERATE_VIDEO, GENERATE_VIDEO_FROM_IMAGE, EXECUTE_BROWSER_TASK,
        TRANSCRIBE_AUDIO, GENERATE_AUDIO, VOICE_SESSION, ANALYZE_VIDEO, PROCESS_VIDEO,
        SUMMARIZE_DOCUMENTS, COMPARE_DOCUMENTS, "invoke_private_api",
    } == JOB_CAPABILITIES  # fmt: skip


def test_the_shipped_file_loads_and_keeps_gpu_pools_to_one_job() -> None:
    config = load_pools(SHIPPED, JOB_CAPABILITIES)
    for gpu in ("llm", "embeddings", "vision"):
        assert config.pools[gpu].max_running == 1
    assert config.pool_for("ask") == "llm"
    assert config.priority_for("ask") > config.priority_for("index_document")
    assert config.aging_seconds == 300


def base() -> dict[str, Any]:
    return {
        "id": "worker_pools_v1", "version": 1,
        "pools": {"cpu": {"workers": 1, "max_running": 1}, "llm": {"workers": 1, "max_running": 1}},
        "capabilities": {c: {"pool": "cpu", "deadline_seconds": 600} for c in JOB_CAPABILITIES}
                        | {"ask": {"pool": "llm", "deadline_seconds": 600}},
    }  # fmt: skip


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: d["capabilities"].pop("ask"), "without a pool"),
        (
            lambda d: d["capabilities"].__setitem__(
                "drop_tables", {"pool": "cpu", "deadline_seconds": 600}
            ),
            "not jobs",
        ),
        (
            lambda d: d["capabilities"].__setitem__(
                "ask", {"pool": "vision", "deadline_seconds": 600}
            ),
            "undefined pool",
        ),
        (lambda d: d["pools"]["llm"].__setitem__("workers", 0), "no workers"),
        (lambda d: d["pools"].__setitem__("audio", {"workers": 1, "max_running": 1}), "no capab"),
        (lambda d: d["pools"]["cpu"].update(workers=2, max_running=1), "below its worker count"),
    ],
)
def test_ambiguous_files_are_refused(change: Any, message: str) -> None:
    data = base()
    change(data)
    with pytest.raises(PoolError, match=message):
        PoolConfig.model_validate(data).check(JOB_CAPABILITIES)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d["pools"].__setitem__("gpu_turbo", {"workers": 1, "max_running": 1}),
        lambda d: d["capabilities"].__setitem__(
            "ask", {"pool": "llm", "priority": 10, "deadline_seconds": 600}
        ),
        lambda d: d["capabilities"].__setitem__("ask", {"pool": "llm"}),  # no deadline (R2)
        lambda d: d["capabilities"].__setitem__("ask", {"pool": "llm", "deadline_seconds": 5}),
        lambda d: d["pools"]["cpu"].__setitem__("shell", "/bin/sh"),
    ],
)
def test_unknown_pools_out_of_range_priorities_and_extra_keys_do_not_parse(change: Any) -> None:
    data = base()
    change(data)
    with pytest.raises(ValueError):  # noqa: PT011 - pydantic's ValidationError
        PoolConfig.model_validate(data)


def test_a_caller_cannot_choose_a_pool_or_priority() -> None:
    schema = SUBMIT_MOCK_TASK.input_schema
    assert schema.get("additionalProperties") is False
    properties = schema.get("properties", {})
    assert isinstance(properties, dict)
    assert not {"pool", "priority"} & set(properties)


def test_the_default_pool_file_does_not_depend_on_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a gateway started from another folder refused to start (relative path)."""
    from pel_core.settings import Settings

    monkeypatch.chdir(tmp_path)
    for key in [k for k in __import__("os").environ if k.startswith("PEL_")]:
        monkeypatch.delenv(key)
    pool_file = Settings().pool_file
    assert pool_file.is_absolute()
    load_pools(pool_file, JOB_CAPABILITIES)
