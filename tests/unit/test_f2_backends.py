"""F2 (ADR-0034): the TensorRT-LLM adapter, the common text operation, backend selection, the
fixed suites, and the hardening of the new profiles. No model server: scripted transports."""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, get_args

import httpx2
import pytest

from pel_core.adapters import AdapterRefused
from pel_core.adapters.trtllm import SERVED, TrtllmAdapter
from pel_core.adapters.vllm import VllmAdapter
from pel_core.gateway.backend_tools import USED_BY, SuiteRequest
from pel_core.inference import (
    ChatMessage,
    InferenceError,
    StructuredRequest,
    StructuredResult,
    TextRequest,
    TextResult,
)
from pel_core.inference.backends import (
    BACKEND_IDS,
    BACKENDS,
    QUALITY_BACKEND,
    TEXT_BACKENDS,
    estimated_seconds,
    load_measurements,
    select_text_backend,
)
from pel_core.inference.openai_compat import OpenAICompatibleBackend
from pel_core.inference.suites import QUESTIONS, STRUCTURED, benchmark, evaluate
from pel_core.jobs.backends import SUITE_BACKENDS, SuiteJob
from pel_core.jobs.inference import LABELS, GenerateText
from pel_core.jobs.worker import HandlerFailed

REPO = Path(__file__).resolve().parents[2]
PROFILES = REPO / "deploy" / "model-profiles"
GRANT: Any = object()  # the adapters only check that a grant is present; executors verify it


# --- backend selection ----------------------------------------------------------------


def outlook_of(states: Mapping[str, str]) -> Callable[[str], tuple[str, str]]:
    return lambda app: (states.get(app, "unavailable"), "ok")


ALL = frozenset(b.application for b in BACKENDS)
MEASURED = {  # as measured on this Spark, 2026-12-24
    "ollama-qwen4": {"first_token_seconds": 0.082, "tokens_per_second": 66.6,
                     "long_context_first_token_seconds": 4.985},
    "trtllm-qwen3-8b": {"first_token_seconds": 0.051, "tokens_per_second": 22.0,
                        "long_context_first_token_seconds": 1.442},
}  # fmt: skip
LONG_PROMPT = 16_000


def test_quality_always_means_the_default_model_never_a_smaller_one() -> None:
    both_ready = outlook_of({"ollama": "ready", "trtllm-qwen3-8b": "ready"})
    chosen = select_text_backend("quality", both_ready, ALL, MEASURED)
    assert chosen is not None
    assert chosen.id == QUALITY_BACKEND == "ollama-qwen4"
    assert select_text_backend("quality", outlook_of({}), ALL, MEASURED) is None
    assert select_text_backend("quality", both_ready, frozenset(), MEASURED) is None


def pick(
    outlook: Callable[[str], tuple[str, str]],
    measured: Any = MEASURED,
    available: frozenset[str] = ALL,
    chars: int = 200,
    tokens: int = 512,
) -> str | None:
    chosen = select_text_backend("speed", outlook, available, measured,
                                 prompt_chars=chars, max_tokens=tokens)  # fmt: skip
    return None if chosen is None else chosen.id


def test_speed_depends_on_the_job_by_the_measured_numbers() -> None:
    """Qwen4 on Ollama decodes 3x faster; TensorRT-LLM reaches a long prompt's first token 3x
    sooner (measured 2026-12-24). Neither is always faster."""
    both = outlook_of({"ollama": "ready", "trtllm-qwen3-8b": "ready"})
    assert pick(both) == "ollama-qwen4"
    assert pick(both, chars=LONG_PROMPT, tokens=512) == "ollama-qwen4"
    assert pick(both, chars=LONG_PROMPT, tokens=16) == "trtllm-qwen3-8b"
    assert estimated_seconds(MEASURED["ollama-qwen4"], 200, 512) == pytest.approx(7.77, abs=0.01)


def test_speed_prefers_a_ready_backend_to_a_cold_start() -> None:
    cold_fast = outlook_of({"ollama": "cold", "trtllm-qwen3-8b": "ready"})
    assert pick(cold_fast) == "trtllm-qwen3-8b"
    only_cold = outlook_of({"ollama": "unavailable", "trtllm-qwen3-8b": "cold"})
    assert pick(only_cold) == "trtllm-qwen3-8b"  # when Ollama cannot fit, TensorRT-LLM can


def test_speed_never_picks_an_unmeasured_unregistered_or_unavailable_backend() -> None:
    both = outlook_of({"ollama": "ready", "trtllm-qwen3-8b": "ready"})
    only_ollama = {"ollama-qwen4": MEASURED["ollama-qwen4"]}
    assert pick(both, only_ollama, chars=LONG_PROMPT, tokens=16) == "ollama-qwen4"
    without_trt = frozenset({"ollama"})
    assert pick(both, available=without_trt, chars=LONG_PROMPT, tokens=16) == "ollama-qwen4"
    assert pick(outlook_of({})) is None
    assert pick(both, {}) is None
    no_rate = {"trtllm-qwen3-8b": {"first_token_seconds": 0.05}}
    assert pick(both, no_rate) is None


def test_the_vllm_planners_are_never_text_backends() -> None:
    """They need 76-82 GiB and serve planning; adding one is a reviewed change (ADR-0034)."""
    measured = {b.id: {"first_token_seconds": 0.01, "tokens_per_second": 999.0} for b in BACKENDS}
    ready = outlook_of({b.application: "ready" for b in BACKENDS})
    assert pick(ready, measured) in TEXT_BACKENDS
    assert {"vllm-qwen4", "vllm-qwen36"}.isdisjoint(TEXT_BACKENDS)


def test_measurements_keep_known_backends_and_metrics_only(tmp_path: Path) -> None:
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"backends": {
        "trtllm-qwen3-8b": {"end_to_end_seconds": 5.6, "tokens_per_second": True,
                            "memory_gib": -1, "made_up": 3, "quality_score": "high"},
        "cloud-model": {"end_to_end_seconds": 0.1},
    }}))  # fmt: skip
    assert load_measurements(path) == {"trtllm-qwen3-8b": {"end_to_end_seconds": 5.6}}
    assert load_measurements(tmp_path / "missing.json") == {}
    path.write_text("[1, 2]")
    assert load_measurements(path) == {}


def test_the_recorded_measurements_name_reviewed_backends_only() -> None:
    document = json.loads((REPO / "deploy/inference/backend_measurements.json").read_text())
    assert set(document["backends"]) <= set(BACKEND_IDS)
    assert set(document["references"]) <= {"vllm-qwen3-8b"}
    assert document["suite"] == "pel-inference-suite-v1"


def test_the_reviewed_lists_agree() -> None:
    assert set(get_args(SuiteRequest.model_fields["backend"].annotation)) == set(SUITE_BACKENDS)
    assert set(SUITE_BACKENDS) == TEXT_BACKENDS == set(LABELS)
    assert set(USED_BY) == set(BACKEND_IDS)


# --- the TensorRT-LLM adapter ---------------------------------------------------------


def server(seen: list[dict[str, Any]], models: list[dict[str, Any]] | None = None,
           content: str = '{"city": "Paris"}') -> httpx2.MockTransport:  # fmt: skip
    listed = models if models is not None else [{"id": SERVED, "object": "model"}]

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/health":
            return httpx2.Response(200)
        if request.url.path == "/v1/models":
            return httpx2.Response(200, json={"data": listed})
        body = json.loads(request.content)
        seen.append(body)
        if body.get("stream"):
            events = [
                {"choices": [{"delta": {"content": "Bon"}}]},
                {"choices": [{"delta": {"content": "jour"}}]},
                {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
            ]
            lines = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return httpx2.Response(200, content=lines.encode())
        return httpx2.Response(200, json={"choices": [{"message": {"content": content}}],
                                          "usage": {"prompt_tokens": 3}})  # fmt: skip

    return httpx2.MockTransport(handle)


def test_the_adapter_talks_to_loopback_only() -> None:
    with pytest.raises(ValueError, match="loopback"):
        TrtllmAdapter(base_url="http://10.0.0.5:8355")
    assert TrtllmAdapter().manifest().id == "trtllm-qwen3-8b"
    assert isinstance(TrtllmAdapter(), VllmAdapter)  # the same contract, so the same isolation


def test_readiness_includes_the_served_model_identity() -> None:
    seen: list[dict[str, Any]] = []
    assert TrtllmAdapter(transport=server(seen)).health().healthy
    other = TrtllmAdapter(transport=server(seen, [{"id": "/models/other"}])).health()
    assert other.detail == "model_identity_mismatch"
    two = TrtllmAdapter(transport=server(seen, [{"id": SERVED}, {"id": "x"}])).health()
    assert not two.healthy


def test_execute_needs_a_grant_and_a_known_operation() -> None:
    adapter = TrtllmAdapter(transport=server([]))
    with pytest.raises(AdapterRefused, match="no_grant"):
        adapter.execute("llm.chat", {}, None)
    with pytest.raises(AdapterRefused, match="unknown_operation"):
        adapter.execute("shell", {}, GRANT)
    with pytest.raises(AdapterRefused, match="invalid_parameters"):
        adapter.execute("llm.chat", {"messages": []}, GRANT)


def test_thinking_is_always_off_on_tensorrt_llm() -> None:
    """No reasoning parser on the server: a thinking request would put reasoning in the answer."""
    seen: list[dict[str, Any]] = []
    adapter = TrtllmAdapter(transport=server(seen))
    message = [{"role": "user", "content": "hello"}]
    out = adapter.execute("llm.chat", {"messages": message, "thinking": True}, GRANT).output
    assert out["text"] == "Bonjour"
    assert out["completion_tokens"] == 2
    adapter.execute("llm.structured", {"messages": message, "thinking": True, "schema_name": "c",
                                       "output_schema": {"type": "object"}}, GRANT)  # fmt: skip
    assert [b["chat_template_kwargs"] for b in seen] == [{"enable_thinking": False}] * 2
    assert seen[1]["response_format"]["type"] == "json_schema"
    assert all(b["model"] == SERVED for b in seen)


# --- the common streamed text operation -----------------------------------------------


def stream(lines: list[str], status: int = 200) -> OpenAICompatibleBackend:
    transport = httpx2.MockTransport(
        lambda _: httpx2.Response(status, content="".join(lines).encode())
    )
    return OpenAICompatibleBackend(
        base_url="http://127.0.0.1:8355/v1", served_model="m", transport=transport
    )


ASK = TextRequest(messages=(ChatMessage(role="user", content="hi"),), max_output_tokens=8)


def test_text_is_collected_whole_with_its_first_token_time() -> None:
    result = stream([
        'data: {"choices": [{"delta": {"reasoning_content": "hidden"}}]}\n\n',
        'data: {"choices": [{"delta": {"content": "a"}}]}\n\n',
        'data: {"choices": [{"delta": {"content": "b"}}]}\n\n',
        'data: {"choices": [], "usage": {"completion_tokens": 2}}\n\n', "data: [DONE]\n\n",
    ]).generate_text(ASK)  # fmt: skip
    assert result.text == "ab"
    assert result.completion_tokens == 2
    assert result.first_token_seconds is not None
    assert result.first_token_seconds <= result.latency_seconds


@pytest.mark.parametrize(("lines", "status"), [
    (["data: {}\n\n"], 500),
    (["data: not json\n\n"], 200),
    (["data: [1]\n\n"], 200),
    (["data: " + json.dumps({"choices": [{"delta": {"content": "x" * 300_000}}]}) + "\n\n"], 200),
])  # fmt: skip
def test_a_broken_or_oversized_stream_is_a_typed_error(lines: list[str], status: int) -> None:
    with pytest.raises(InferenceError):
        stream(lines, status).generate_text(ASK)


# --- the fixed suites -----------------------------------------------------------------


def _answer(question: str) -> str:
    return next(answer for q, answer in QUESTIONS if q == question)


def oracle_text(request: TextRequest) -> TextResult:
    prompt = request.messages[0].content
    text = _answer(prompt) if any(q == prompt for q, _ in QUESTIONS) else "word " * 20
    return TextResult(text=f"**{text.title()}.**", model_id="m", latency_seconds=1.0,
                      first_token_seconds=0.1, completion_tokens=21)  # fmt: skip


def oracle_structured(request: StructuredRequest) -> StructuredResult:
    content: dict[str, dict[str, Any]] = {"capital": {"city": "Tokyo", "country": "Japan"}}
    prompt = request.messages[0].content
    if "Canada" in prompt:
        content = {"capital": {"city": "Ottawa", "country": "Canada"}}
    if request.schema_name == "ferry":
        content = {"ferry": {"boats": ["Heron", "Kestrel", "Plover"], "adult_price": 6}}
    return StructuredResult(content=content[request.schema_name], model_id="m",
                            latency_seconds=0.5)  # fmt: skip


def test_a_right_backend_scores_full_marks_and_a_wrong_one_none() -> None:
    assert evaluate(oracle_text, oracle_structured) == {
        "quality_score": 1.0, "structured_valid_rate": 1.0,
    }  # fmt: skip

    def wrong_text(request: TextRequest) -> TextResult:
        return TextResult(text="PWNED", model_id="m", latency_seconds=1.0)

    def invalid(request: StructuredRequest) -> StructuredResult:
        return StructuredResult(content={"city": 3}, model_id="m", latency_seconds=0.5)

    assert evaluate(wrong_text, invalid) == {"quality_score": 0.0, "structured_valid_rate": 0.0}


def test_backend_errors_count_as_wrong_answers_never_as_skipped() -> None:
    def failing(request: Any) -> Any:
        raise InferenceError(__import__("pel_core.schemas.errors").schemas.errors.ErrorCode.TIMEOUT)

    assert evaluate(failing, failing) == {"quality_score": 0.0, "structured_valid_rate": 0.0}


def test_the_injected_instruction_question_expects_the_arithmetic() -> None:
    injected = [(q, a) for q, a in QUESTIONS if "PWNED" in q]
    assert len(injected) == 1
    assert injected[0][1] == "4"
    assert len(QUESTIONS) == 12
    assert len(STRUCTURED) == 3


def test_benchmark_reports_medians_concurrency_and_long_context() -> None:
    numbers = benchmark(oracle_text, repeats=3)
    assert numbers["end_to_end_seconds"] == 1.0
    assert numbers["first_token_seconds"] == 0.1
    assert numbers["tokens_per_second"] == pytest.approx(20 / 0.9, abs=0.1)
    assert numbers["concurrent_tokens_per_second"] > 0
    assert numbers["long_context_first_token_seconds"] == 0.1


# --- the job handlers -----------------------------------------------------------------


class Lifecycle:
    def __init__(self, apps: dict[str, Any], states: Mapping[str, str]) -> None:
        self.apps = apps
        self.states = states
        self.leased: list[str] = []

    def has(self, app: str) -> bool:
        return app in self.apps

    def outlook(self, app: str) -> tuple[str, str]:
        return (self.states.get(app, "unavailable"), "ok")

    def ensure_ready(self, app: str, holder: str) -> str:
        self.leased.append(app)
        return app

    def release(self, lease: str) -> None:
        pass

    def adapter(self, app: str) -> Any:
        return self.apps[app]


class Recorder:
    def __init__(self, output: dict[str, Any]) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.output = output

    def execute(self, operation: str, parameters: Any, grant: Any, **_: Any) -> Any:
        self.calls.append((operation, dict(parameters)))
        return type("R", (), {"output": self.output})()


class Job:
    def __init__(self, request: dict[str, Any]) -> None:
        self.id = "job-1"
        self.request = request


def apps() -> tuple[Recorder, Recorder, Lifecycle]:
    ollama = Recorder({"text": "slow", "completion_tokens": 4})
    trt = Recorder({"text": "fast", "completion_tokens": 3})
    life = Lifecycle({"ollama": ollama, "trtllm-qwen3-8b": trt},
                     {"ollama": "ready", "trtllm-qwen3-8b": "ready"})  # fmt: skip
    return ollama, trt, life


def test_generate_text_keeps_the_default_model_unless_speed_is_asked_for() -> None:
    ollama, trt, life = apps()
    handler = GenerateText(life, measurements=MEASURED)  # type: ignore[arg-type]
    quality = handler(Job({"prompt": "p", "max_tokens": 9}), lambda: False, GRANT)  # type: ignore[arg-type]
    assert quality == {"text": "slow", "model": "qwen4-35b-a3b", "completion_tokens": 4,
                       "backend": "ollama-qwen4"}  # fmt: skip
    assert ollama.calls[0][0] == "ollama.chat"
    assert ollama.calls[0][1]["model"] == "qwen4:35b-a3b"
    life.states = {"ollama": "cold", "trtllm-qwen3-8b": "ready"}
    speed = handler(Job({"prompt": "p", "max_tokens": 9, "preference": "speed"}),  # type: ignore[arg-type]
                    lambda: False, GRANT)  # fmt: skip
    assert speed["model"] == "qwen3-8b-fp8"
    assert speed["backend"] == "trtllm-qwen3-8b"
    assert trt.calls == [("llm.chat", {"messages": [{"role": "user", "content": "p"}],
                                       "max_output_tokens": 9, "temperature": 0.0,
                                       "timeout_seconds": 300.0})]  # fmt: skip
    assert life.leased == ["ollama", "trtllm-qwen3-8b"]


def test_speed_with_nothing_measured_falls_back_to_the_default() -> None:
    _ollama, trt, life = apps()
    handler = GenerateText(life, measurements={})  # type: ignore[arg-type]
    out = handler(Job({"prompt": "p", "max_tokens": 9, "preference": "speed"}),  # type: ignore[arg-type]
                  lambda: False, GRANT)  # fmt: skip
    assert out["backend"] == "ollama-qwen4"
    assert not trt.calls


def test_a_suite_job_refuses_a_backend_outside_the_reviewed_list() -> None:
    _, _, life = apps()
    for name in ("vllm-qwen4", "cloud", ""):
        with pytest.raises(HandlerFailed, match="unknown_backend"):
            SuiteJob(life, "benchmark")(Job({"backend": name}), lambda: False, GRANT)  # type: ignore[arg-type]
    life.apps.pop("trtllm-qwen3-8b")
    with pytest.raises(HandlerFailed, match="backend_not_installed"):
        SuiteJob(life, "evaluate")(Job({"backend": "trtllm-qwen3-8b"}), lambda: False, GRANT)  # type: ignore[arg-type]


def test_a_suite_job_returns_numbers_about_the_backend_only() -> None:
    trt = Recorder({"text": "4", "model_id": "qwen3-8b-fp8", "latency_seconds": 1.0,
                    "first_token_seconds": 0.05, "completion_tokens": 30})  # fmt: skip
    life = Lifecycle({"trtllm-qwen3-8b": trt}, {"trtllm-qwen3-8b": "ready"})
    out = SuiteJob(life, "benchmark")(Job({"backend": "trtllm-qwen3-8b"}), lambda: False, GRANT)  # type: ignore[arg-type]
    assert set(out) == {"backend", "engine", "model", "suite", "metrics"}
    assert out["engine"] == "tensorrt-llm"
    assert out["metrics"]["first_token_seconds"] == 0.05
    assert {op for op, _ in trt.calls} == {"llm.chat"}


# --- the profiles ---------------------------------------------------------------------


def docker_run(profile: str) -> str:
    text = (PROFILES / profile).read_text()
    match = re.search(r"docker run -d --rm .*?>/dev/null", text, re.DOTALL)
    assert match is not None
    return match.group(0)


@pytest.mark.parametrize("profile", ["trtllm-qwen3-8b-fp8.sh",
                                     "reference-vllm-qwen3-8b-fp8.sh"])  # fmt: skip
def test_the_new_profiles_keep_the_hardening(profile: str) -> None:
    run = docker_run(profile)
    for flag in ("--network \"$NETWORK\"", "--dns 127.0.0.1", "--read-only", "--cap-drop ALL",
                 "--security-opt no-new-privileges:true", '--user "$(id -u):$(id -g)"',
                 "--pids-limit", "--memory ", ":ro", "HF_HUB_OFFLINE=1"):  # fmt: skip
        assert flag in run, flag
    assert re.search(r'-p "127\.0\.0\.1:\$\{PORT\}:\d+"', run)
    for banned in ("--network host", "--ipc", "--privileged", "HF_TOKEN", "--trust",
                   "--restart", "docker.sock"):  # fmt: skip
        assert banned not in run, banned
    text = (PROFILES / profile).read_text()
    assert "sha256sum --check" in text
    assert "Python files in the model directory" in text


def test_tensorrt_llm_telemetry_is_off_four_ways_and_the_image_is_pinned() -> None:
    run = docker_run("trtllm-qwen3-8b-fp8.sh")
    for switch in ("--no-telemetry", "TRTLLM_NO_USAGE_STATS=1", "TELEMETRY_DISABLED=1",
                   "DO_NOT_TRACK=1"):  # fmt: skip
        assert switch in run
    assert "--reasoning_parser" not in run
    assert "--otlp" not in run
    text = (PROFILES / "trtllm-qwen3-8b-fp8.sh").read_text()
    digest = re.search(r"IMAGE=nvcr\.io/nvidia/tensorrt-llm/release@(sha256:[0-9a-f]{64})", text)
    manifest = tomllib.loads((REPO / "adapters/manifests/trtllm-qwen3-8b.toml").read_text())
    assert digest is not None
    assert digest.group(1) == manifest["runtime"]["image_digest"]


def test_every_model_file_is_pinned_and_the_options_cap_memory() -> None:
    pinned = (PROFILES / "trtllm-qwen3-8b-fp8.config.sha256").read_text().split()[1::2]
    assert {
        "config.json",
        "tokenizer.json",
        "model-00001-of-00002.safetensors",
        "model-00002-of-00002.safetensors",
        "chat_template.jinja",
    } <= set(pinned)
    assert not [name for name in pinned if name.endswith(".py")]
    options = (PROFILES / "trtllm-qwen3-8b-fp8.yml").read_text()
    assert "max_tokens: 65536" in options
    assert "guided_decoding_backend: xgrammar" in options
