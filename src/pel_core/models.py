"""The local models MCP-PEL serves, and the tools each one backs (F1, ADR-0033).

A reviewed list, kept equal to what the deployment actually runs by ``tests/unit/test_f1_models``:
the Ollama names are the keys of ``deploy/model-profiles/ollama-models.lock.json``, the vLLM
models are the ones the reviewed profiles start, and the image checkpoint is the ComfyUI
adapter's. Licences were read from each model's own licence file or card
(``docs/references/MODEL_SELECTION.md``, ``docs/LICENSES.md``).

Definitions only: whether a model is ready comes from the lifecycle manager at the time of asking.
"""

from __future__ import annotations

from dataclasses import dataclass

from pel_core.jobs.ask import FALLBACK_APP, PLANNER_APP
from pel_core.jobs.images import IMAGE_APP
from pel_core.jobs.inference import TEXT_APP, TEXT_MODEL


@dataclass(frozen=True)
class LocalModel:
    id: str
    application: str
    kind: str
    """``text_and_vision``, ``embedding``, ``planner``, ``planner_fallback``, ``image``,
    ``video``, ``speech_to_text`` or ``text_to_speech``."""
    tools: tuple[str, ...]
    """The MCP tools that use this model. A person sees the model only if they may use one."""
    licence: str


SPEECH_APP = "sherpa-onnx"
"""A library inside a confined step, not an application MCP-PEL starts (ADR-0050)."""

EMBEDDING_MODEL = "nomic-embed-text:latest"

MODELS: tuple[LocalModel, ...] = (
    LocalModel(TEXT_MODEL, TEXT_APP, "text_and_vision",
               ("generate_text", "generate_structured_output", "analyze_image",
                "answer_from_documents",
                "start_vision_session", "analyze_document", "analyze_video",
                "build_knowledge_graph", "answer_from_graph", "summarize_documents",
                "compare_documents"), "Apache-2.0"),
    LocalModel(EMBEDDING_MODEL, TEXT_APP, "embedding",
               ("index_document", "search_documents", "answer_from_documents",
                "generate_embeddings", "answer_from_graph"), "Apache-2.0"),
    LocalModel("Qwen4-35B-A3B-FP8", PLANNER_APP, "planner", ("ask", "run_agent"), "Apache-2.0"),
    LocalModel("Qwen3.6-35B-A3B-FP8", FALLBACK_APP, "planner_fallback", ("ask", "run_agent"),
               "Apache-2.0"),
    LocalModel("DreamShaper_8_pruned", IMAGE_APP, "image", ("generate_image",),
               "other (SD 1.5 derivative; inferred CreativeML OpenRAIL-M)"),
    LocalModel("Wan2.2-TI2V-5B", IMAGE_APP, "video",
               ("generate_video", "generate_video_from_image"), "Apache-2.0"),
    # A1 speech (ADR-0050): loaded by each confined step; no server, no lifecycle.
    LocalModel("parakeet-tdt-0.6b-v3-int8", SPEECH_APP, "speech_to_text",
               ("transcribe_audio", "start_voice_session"), "CC-BY-4.0 (NVIDIA)"),
    LocalModel("kokoro-82m-v1.0", SPEECH_APP, "text_to_speech",
               ("generate_audio", "start_voice_session"), "Apache-2.0"),
)  # fmt: skip

MODEL_IDS = tuple(m.id for m in MODELS)


def model(model_id: str) -> LocalModel | None:
    return next((m for m in MODELS if m.id == model_id), None)
