"""Handlers for the job capabilities. Called by GatewayService after identity and the policy
check for the tool, so each call is reauthorized from scratch.

Ownership is the second check: a job that belongs to someone else (another user, tenant or
agent) is answered exactly like a job id that does not exist.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Annotated, Any, Literal, cast

from pydantic import Field, JsonValue

from pel_core.adapters.live import LiveTexts
from pel_core.artifacts import ArtifactStore
from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.jobs import Job, JobConflict, JobState, PostgresJobStore
from pel_core.jobs.store import JobRefused
from pel_core.media import DOCUMENT_FORMATS, SCANS
from pel_core.registry.jobs import (
    ASK_INTENTS,
    ASK_MAX_LISTED,
    ASK_MAX_RELEASES,
    ASK_MAX_RESULTS,
    ASK_MAX_STEPS,
    ASK_OUTCOMES,
    ASK_STEP_RESULTS,
)
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext
from pel_core.structured import MAX_SCHEMA_CHARS, SchemaRefused, read_schema

MOCK_CAPABILITY = "mock_long_task"
TEXT_CAPABILITY = "generate_text"
ASK_CAPABILITY = "ask"
IMAGE_CAPABILITY = "analyze_image"
JOB_POLICY_NAMES = {
    "run_workflow": "run_workflow",
    "run_agent": "run_agent",
    "apply_code_change": "apply_code_change",
    "vision_session": "start_vision_session",
    "send_agent_notification": "send_agent_notification",
    IMAGE_CAPABILITY: "analyze_image",
    "generate_image": "generate_image",
    "generate_video": "generate_video",  # W3 (ADR-0038)
    "generate_video_from_image": "generate_video_from_image",
    "index_document": "index_document",
    "search_documents": "search_documents",
    "answer_from_documents": "answer_from_documents",
    "build_knowledge_graph": "build_knowledge_graph",  # W3 (ADR-0037)
    "answer_from_graph": "answer_from_graph",
    "summarize_documents": "summarize_documents",  # ADR-0056
    "compare_documents": "compare_documents",
    MOCK_CAPABILITY: "submit_mock_task",
    TEXT_CAPABILITY: "generate_text",
    "generate_structured_output": "generate_structured_output",  # ADR-0047
    ASK_CAPABILITY: "ask",
    "analyze_document": "analyze_document",  # F1 (ADR-0033)
    "generate_embeddings": "generate_embeddings",
    "benchmark_model": "benchmark_model",  # F2 (ADR-0034)
    "evaluate_model": "evaluate_model",
    "execute_browser_task": "execute_browser_task",  # ADR-0048
    "transcribe_audio": "transcribe_audio",  # A1 speech (ADR-0050)
    "generate_audio": "generate_audio",
    "voice_session": "start_voice_session",
    "analyze_video": "analyze_video",  # recorded video (ADR-0051)
    "process_video": "process_video",
    "invoke_private_api": "invoke_private_api",  # ADR-0052
}
"""Which public capability's policy governs each internal job capability (for grants)."""
READABLE = frozenset({"text/plain", *DOCUMENT_FORMATS, *SCANS})
"""What ``analyze_document`` reads: text, PDF, Word, Excel, PowerPoint, PNG or JPEG scans."""
Payload = dict[str, JsonValue]
Permits = Callable[[TrustedContext, str], "bool | None"]
"""True when the caller may use the tool now, False when not, None when the name is not a gateway
tool at all (a workflow transform, an agent's workspace tool)."""
_SAFE_CODE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")

_UNFINISHED_RESULT = {
    JobState.QUEUED: ErrorCode.RESOURCE_QUEUED,
    JobState.RUNNING: ErrorCode.RESOURCE_QUEUED,
    JobState.RETRY_WAIT: ErrorCode.RESOURCE_QUEUED,
    JobState.CANCEL_REQUESTED: ErrorCode.RESOURCE_QUEUED,
    JobState.CANCELED: ErrorCode.CANCELED,
    JobState.TIMED_OUT: ErrorCode.TIMEOUT,
    JobState.FAILED: ErrorCode.INTERNAL_ERROR,
}


class MockTaskRequest(Contract):
    duration_ms: Annotated[int, Field(ge=1, le=60_000)]
    value: Annotated[int, Field(ge=0, le=1_000_000)]
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


GENERATE_TEXT_ARGUMENT_BYTES = 100_000
"""16,000 characters escaped at up to 6 bytes each, plus the other fields."""


class GenerateTextRequest(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=16_000)]
    max_tokens: Annotated[int, Field(ge=1, le=2048)] = 512
    preference: Literal["quality", "speed"] = "quality"
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 15
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


class StructuredRequest(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=16_000)]
    json_schema: Annotated[str, Field(min_length=2, max_length=MAX_SCHEMA_CHARS)]
    max_tokens: Annotated[int, Field(ge=16, le=4096)] = 1024
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 15
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


class AskRequest(Contract):
    request: Annotated[str, Field(min_length=1, max_length=2000)]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20
    idempotency_key: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{8,64}$")] | None = None


ASK_ARGUMENT_BYTES = 16_000
"""2,000 characters escaped at up to 6 bytes each, plus the other fields."""


class AnalyzeImageRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    task: Literal["describe", "list_objects"] = "describe"
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class AnalyzeDocumentRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class EmbeddingsRequest(Contract):
    texts: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=2000)]],
        Field(min_length=1, max_length=16),
    ]
    purpose: Literal["document", "query"] = "document"
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class GenerateImageRequest(Contract):
    prompt: Annotated[str, Field(min_length=1, max_length=500)]
    negative_prompt: Annotated[str, Field(max_length=300)] = "text, watermark, signature"
    width: Literal[512, 576, 640, 704, 768] = 512
    height: Literal[512, 576, 640, 704, 768] = 512
    steps: Annotated[int, Field(ge=1, le=40)] = 20
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 20


class JobRef(Contract):
    job_id: Annotated[str, Field(pattern=r"^job-[0-9a-f]{32}$")]


class _NoArguments(Contract):
    pass


class GenerateVideoRequest(Contract):
    """W3 (ADR-0038): typed choices only; the template, model and frame count are fixed here."""

    prompt: Annotated[str, Field(min_length=1, max_length=500)]
    negative_prompt: Annotated[str, Field(max_length=300)] | None = None
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    resolution: Literal["480p", "720p"] = "480p"
    duration_seconds: Annotated[int, Field(ge=1, le=5)] = 3
    fps: Literal[16, 24] = 24
    steps: Annotated[int, Field(ge=4, le=40)] = 20
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] = 0
    wait_seconds: Annotated[int, Field(ge=0, le=20)] = 0


class GenerateVideoFromImageRequest(GenerateVideoRequest):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]


def _public_agent(result: dict[str, Any]) -> Payload:
    """An agent job's declared fields only: the answer, its label and the steps' outcomes. Tool
    results themselves never leave in this form."""
    steps: list[JsonValue] = []
    for entry in result.get("steps", [])[:24]:
        item: dict[str, JsonValue] = {
            "id": str(entry["id"]),
            "tool": str(entry["tool"])[:40],
            "outcome": str(entry["outcome"])[:48],
            "label": None if entry.get("label") is None else str(entry["label"]),
        }
        if entry.get("receipt_id"):
            item["receipt_id"] = str(entry["receipt_id"])
        if entry.get("document_ids"):
            item["document_ids"] = list[JsonValue](str(d) for d in entry["document_ids"][:10])
        steps.append(item)
    answer = result.get("answer")
    public: dict[str, JsonValue] = {
        "profile": str(result["profile"]),
        "digest": str(result["digest"]),
        "answer": None if answer is None else str(answer)[:800],
        "stopped": str(result["stopped"]),
        "label": str(result["label"]),
        "turns": int(result["turns"]),
        "steps": steps,
    }
    if "repository" in result:  # a coder job (ADR-0023)
        copy = result["copy"]
        public["repository"] = str(result["repository"])
        public["copy"] = {
            "files": int(copy["files"]),
            "left_out": int(copy["left_out"]),
            "truncated": bool(copy["truncated"]),
        }
        public["change_status"] = str(result["change_status"])
        change = result.get("change")
        public["change"] = None if change is None else _public_change(change)
        if isinstance(result.get("tests"), dict):  # absent in results stored before ADR-0057
            public["tests"] = _public_tests(result["tests"])
    return public


def _public_tests(tests: dict[str, Any]) -> dict[str, JsonValue]:
    """Counts and the redacted end of each run's output (``pel_core.coding.testreport``)."""
    return {
        "runs": int(tests["runs"]),
        "shown": list[JsonValue](
            {"step": str(t["step"]), "outcome": str(t["outcome"]),
             "tests_run": int(t["tests_run"]), "failures": int(t["failures"]),
             "errors": int(t["errors"]),
             "output": None if t["output"] is None else str(t["output"])[-2000:],
             "cut": bool(t["cut"]), "removed": int(t["removed"])}
            for t in tests["shown"][-5:]
        ),
    }  # fmt: skip


def _public_change(change: dict[str, Any]) -> dict[str, JsonValue]:
    shown: dict[str, JsonValue] = {
        "change_id": str(change["change_id"]),
        "base_commit": str(change["base_commit"]),
        "diff_sha256": str(change["diff_sha256"]),
        "artifact_id": str(change["artifact_id"]),
        "files": int(change["files"]),
        "added": int(change["added"]),
        "removed": int(change["removed"]),
    }
    if "paths" in change:  # only when the repository's label is releasable
        shown["paths"] = list[JsonValue](str(p)[:200] for p in change["paths"][:100])
        diff = change.get("diff")
        shown["diff"] = None if diff is None else str(diff)[:16000]
    return shown


def _carried(job: Job) -> set[str]:
    """Every tool whose output a stored result carries: an ask's steps and step results, a
    workflow's nodes and an agent's tool calls that succeeded."""
    names: set[str] = set()
    result = job.result or {}
    for key, field in (("steps", "capability"), ("steps", "tool"), ("lineage", "capability"),
                       ("results", "capability")):  # fmt: skip
        entries = result.get(key)
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict) or not isinstance(entry.get(field), str):
                continue
            if entry.get("outcome", "succeeded") == "succeeded":
                names.add(entry[field])
    return names


def _public_result(job: Job) -> Payload:
    """Only the declared fields of a finished job's result, re-typed. Never the request."""
    return _shape(job.capability, job.result or {})


def _retrieval(result: dict[str, Any]) -> dict[str, JsonValue]:
    """How the passages were found (ADR-0055); left out for results stored before that."""
    how = result.get("retrieval")
    if not isinstance(how, dict):
        return {}
    return {"retrieval": {"strategy": str(how["strategy"]),
                          "used": list[JsonValue](str(u) for u in how["used"][:3]),
                          "reason": str(how["reason"])}}  # fmt: skip


def _reading(capability: str, result: dict[str, Any]) -> Payload:
    """A summary or comparison (ADR-0056): the points that held and the passages they cite."""

    def cited(point: dict[str, Any], length: int) -> dict[str, JsonValue]:
        return {"text": str(point["text"])[:length],
                "citations": list[JsonValue](int(n) for n in point["citations"][:5])}  # fmt: skip

    documents: list[JsonValue] = []
    for d in result["documents"][:8]:
        read: dict[str, JsonValue] = {
            "document_id": str(d["document_id"]), "label": str(d["label"]),
            "passages_read": int(d["passages_read"]), "passages_total": int(d["passages_total"]),
        }  # fmt: skip
        if capability == "summarize_documents":
            read["points"] = list[JsonValue](cited(p, 400) for p in d["points"][:8])
            read["dropped"] = int(d["dropped"])
        documents.append(read)
    shown: Payload = {
        "documents": documents,
        "documents_left_out": int(result["documents_left_out"]),
        "sources": list[JsonValue](
            {"n": int(c["n"]), "document_id": str(c["document_id"]), "chunk": int(c["chunk"]),
             "excerpt": str(c["excerpt"])[:800]}
            for c in result["sources"][:200]
        ),
    }  # fmt: skip
    if capability == "compare_documents":
        shown["points"] = list[JsonValue](
            {"topic": str(p["topic"])[:120], "relation": str(p["relation"]),
             "statements": list[JsonValue](
                 {"document_id": str(s["document_id"]), **cited(s, 300)}
                 for s in p["statements"][:4])}
            for p in result["points"][:8]
        )  # fmt: skip
        shown["dropped"] = int(result["dropped"])
    return shown


def _statement(s: dict[str, Any]) -> dict[str, JsonValue]:
    """One side of a possible contradiction in a graph answer (ADR-0046)."""
    return {"subject": str(s["subject"])[:120], "predicate": str(s["predicate"])[:60],
            "object": str(s["object"])[:120], "denied": bool(s["denied"]),
            "document_id": str(s["document_id"]), "chunk": int(s["chunk"]),
            "evidence": str(s["evidence"])[:300]}  # fmt: skip


def _graph_answer(result: dict[str, Any]) -> Payload:
    """``answer_from_graph``. Results stored before ADR-0046 have no evidence, contradictions or
    cut-off flags: those fields are left out, never made up."""
    said = result.get("answer")
    shown: Payload = {
        "answer": None if said is None else str(said)[:800],
        "grounded": bool(result.get("grounded", False)),
        "citations": list[JsonValue](int(n) for n in result.get("citations", [])[:10]),
        "facts": list[JsonValue](
            {"n": int(f["n"]), "subject": str(f["subject"])[:120],
             "predicate": str(f["predicate"])[:60], "object": str(f["object"])[:120],
             "document_id": str(f["document_id"]), "chunk": int(f["chunk"]),
             **({"evidence": str(f["evidence"])[:300]} if f.get("evidence") else {})}
            for f in result.get("facts", [])[:20]
        ),
        "sources": list[JsonValue](
            {"n": int(c["n"]), "document_id": str(c["document_id"]), "chunk": int(c["chunk"]),
             "excerpt": str(c["excerpt"])[:400]}
            for c in result.get("sources", [])[:5]
        ),
    }  # fmt: skip
    cut = result.get("truncated")
    if isinstance(cut, dict):
        shown["disputed"] = bool(result["disputed"])
        shown["contradictions"] = list[JsonValue](
            {"kind": str(c["kind"]), "first": _statement(c["first"]),
             "second": _statement(c["second"])}
            for c in result["contradictions"][:5]
        )  # fmt: skip
        shown["truncated"] = {"facts": bool(cut["facts"]), "documents": int(cut["documents"]),
                              "contradictions": bool(cut["contradictions"])}  # fmt: skip
    return shown


def _shape(capability: str, result: dict[str, Any]) -> Payload:
    """One capability's result in its declared public shape (also used for an ask's planned
    steps, final stabilization)."""
    if capability == TEXT_CAPABILITY:
        generated: Payload = {
            "text": str(result["text"]),
            "model": str(result["model"]),
            "completion_tokens": int(result["completion_tokens"]),
        }
        if result.get("backend"):  # F2: absent from results stored before it
            generated["backend"] = str(result["backend"])
        return generated
    if capability == "generate_structured_output":  # ADR-0047: validated by the job
        output = result.get("output_json")
        return {
            "valid": bool(result["valid"]) and output is not None,
            "output_json": None if output is None else str(output),
            "problems": [str(p)[:200] for p in result["problems"][:10]],
            "attempts": int(result["attempts"]),
            "model": str(result["model"]),
        }
    if capability in ("benchmark_model", "evaluate_model"):  # F2: numbers only
        return {
            "backend": str(result["backend"]),
            "engine": str(result["engine"]),
            "model": str(result["model"]),
            "suite": str(result["suite"])[:64],
            "metrics": {str(k): float(v) for k, v in result["metrics"].items()
                        if isinstance(v, int | float) and not isinstance(v, bool)},
        }  # fmt: skip
    if capability == ASK_CAPABILITY:
        return _public_ask(result)
    if capability == "run_workflow":
        lineage: list[JsonValue] = []
        for entry in result.get("lineage", [])[:16]:
            item: dict[str, JsonValue] = {
                "node": str(entry["node"]),
                "capability": str(entry["capability"]),
                "outcome": str(entry["outcome"]),
                "label": None if entry.get("label") is None else str(entry["label"]),
            }
            if entry.get("receipt_id"):
                item["receipt_id"] = str(entry["receipt_id"])
            if entry.get("document_ids"):
                item["document_ids"] = list[JsonValue](str(d) for d in entry["document_ids"][:10])
            lineage.append(item)
        outputs: dict[str, JsonValue] = {}
        for name, value in (result.get("outputs") or {}).items():
            outputs[str(name)] = (
                value if isinstance(value, int | float) and not isinstance(value, bool)
                else None if value is None else str(value)[:2000]
            )  # fmt: skip
        return {
            "workflow": str(result["workflow"]),
            "digest": str(result["digest"]),
            "outputs": outputs,
            "label": str(result["label"]),
            "lineage": lineage,
            "fallbacks_used": list[JsonValue](str(f) for f in result.get("fallbacks_used", [])[:8]),
        }
    if capability == "run_agent":
        return _public_agent(result)
    if capability == "vision_session":  # counts and timings only (ADR-0024)
        latency = {k: result.get(k) for k in ("median_latency_ms", "max_latency_ms")}
        return {
            "frames_received": int(result["frames_received"]),
            "frames_processed": int(result["frames_processed"]),
            "frames_skipped": int(result["frames_skipped"]),
            "ended": str(result["ended"]),
            **{k: None if v is None else int(v) for k, v in latency.items()},
        }
    if capability == "execute_browser_task":  # ADR-0048: kinds and outcomes, no page content
        said = result.get("answer")
        return {
            "target": str(result["target"]),
            "simulated": bool(result["simulated"]),
            "ended": str(result["ended"]),
            "answer": None if said is None else str(said)[:800],
            "grounded": bool(result["grounded"]),
            "label": str(result["label"]),
            "steps": int(result["steps"]),
            "actions": list[JsonValue](
                {"n": int(a["n"]), "action": str(a["action"]), "effect": str(a["effect"]),
                 "outcome": str(a["outcome"])}
                for a in result["actions"][:50]
            ),
            "screenshots": list[JsonValue](str(s) for s in result["screenshots"][:8]),
        }  # fmt: skip
    if capability == "send_agent_notification":
        return {
            "sent": bool(result["sent"]),
            "message_id": int(result["message_id"]),
            "destination": str(result["destination"]),
        }
    if capability == "apply_code_change":
        return {
            "change_id": str(result["change_id"]),
            "repository": str(result["repository"]),
            "base_commit": str(result["base_commit"]),
            "branch": str(result["branch"]),
            "commit": str(result["commit"]),
            "files": int(result["files"]),
            "added": int(result["added"]),
            "removed": int(result["removed"]),
        }
    if capability in ("generate_video", "generate_video_from_image"):  # W3 (ADR-0038)
        return {
            "artifact_id": str(result["artifact_id"]), "width": int(result["width"]),
            "height": int(result["height"]), "frames": int(result["frames"]),
            "fps": int(result["fps"]), "duration_seconds": float(result["duration_seconds"]),
            "seed": int(result["seed"]), "workflow": str(result["workflow"]),
        }  # fmt: skip
    if capability == "generate_image":
        return {
            "artifact_id": str(result["artifact_id"]),
            "width": int(result["width"]),
            "height": int(result["height"]),
            "seed": int(result["seed"]),
        }
    if capability == "index_document":
        return {
            "document_id": str(result["document_id"]),
            "chunks": int(result["chunks"]),
            "label": str(result["label"]),
        }
    if capability == "search_documents":
        return {
            "results": list[JsonValue](
                {
                    "document_id": str(r["document_id"]),
                    "chunk": int(r["chunk"]),
                    "score": float(r["score"]),
                    "label": str(r["label"]),
                    "excerpt": None if r["excerpt"] is None else str(r["excerpt"])[:400],
                }
                for r in result.get("results", [])[:10]
            ),
            **_retrieval(result),
        }
    if capability == "build_knowledge_graph":
        return {key: (str(result[key]) if key == "document_id" else int(result[key]))
                for key in ("document_id", "chunks_read", "chunks_total", "entities",
                            "relations", "denied", "dropped") if key in result}  # fmt: skip
    if capability == "answer_from_graph":
        return _graph_answer(result)
    if capability in ("summarize_documents", "compare_documents"):
        return _reading(capability, result)
    if capability == "answer_from_documents":
        answer = result.get("answer")

        def excerpts(key: str) -> list[JsonValue]:
            return [
                {
                    "n": int(c["n"]),
                    "document_id": str(c["document_id"]),
                    "chunk": int(c["chunk"]),
                    "excerpt": str(c["excerpt"])[:400],
                }
                for c in result.get(key, [])[:10]
            ]

        return {
            "answer": None if answer is None else str(answer)[:800],
            "grounded": bool(result.get("grounded", False)),
            "citations": excerpts("citations"),
            "sources": excerpts("sources"),
            **_retrieval(result),
        }
    if capability == "analyze_document":  # F1 (ADR-0033): text only up to L2, set by the job
        text = result.get("text")
        return {
            "artifact_id": str(result["artifact_id"]),
            "format": str(result["format"]),
            "unit_kind": str(result["unit_kind"]),
            "units": int(result["units"]),
            "words": int(result["words"]),
            "tables": int(result["tables"]),
            "headings": [cast("JsonValue", str(h)[:120]) for h in result.get("headings", [])][:20],
            "text": None if text is None else str(text)[:20_000],
            "truncated": bool(result["truncated"]),
            "model_read": bool(result["model_read"]),
            "model_read_pages": int(result.get("model_read_pages", 0)),
            "unread_pages": int(result.get("unread_pages", 0)),
            "label": str(result["label"]),
        }
    if capability == "transcribe_audio":  # A1 (ADR-0050): labels up to L2, set by the job
        return {
            "artifact_id": str(result["artifact_id"]), "text": str(result["text"])[:20_000],
            "truncated": bool(result["truncated"]),
            "duration_seconds": float(result["duration_seconds"]), "label": str(result["label"]),
        }  # fmt: skip
    if capability == "generate_audio":
        return {
            "artifact_id": str(result["artifact_id"]), "voice": str(result["voice"]),
            "duration_seconds": float(result["duration_seconds"]),
        }  # fmt: skip
    if capability == "analyze_video":  # ADR-0051: labels up to L2, set by the job
        summary, words = result.get("summary"), result.get("words")
        return {
            "artifact_id": str(result["artifact_id"]),
            "duration_seconds": float(result["duration_seconds"]),
            "width": int(result["width"]), "height": int(result["height"]),
            "moments": list[JsonValue](
                {"at_seconds": float(m["at_seconds"]), "description": str(m["description"])[:300]}
                for m in result["moments"][:8]
            ),
            "unread_moments": int(result["unread_moments"]),
            "summary": None if summary is None else str(summary)[:800],
            "has_sound": bool(result["has_sound"]),
            "words": None if words is None else str(words)[:8_000],
            "words_truncated": bool(result["words_truncated"]),
            "model_read": bool(result["model_read"]), "label": str(result["label"]),
        }  # fmt: skip
    if capability == "process_video":  # the new file's handle, never its content
        seconds = result.get("duration_seconds")
        return {
            "artifact_id": str(result["artifact_id"]),
            "source_artifact_id": str(result["source_artifact_id"]),
            "operation": str(result["operation"]), "media_type": str(result["media_type"]),
            "duration_seconds": None if seconds is None else float(seconds),
            "truncated": bool(result["truncated"]), "label": str(result["label"]),
        }  # fmt: skip
    if capability == "invoke_private_api":  # ADR-0052: the job kept only the reviewed fields
        return {
            "api": str(result["api"]), "action": str(result["action"]),
            "status": int(result["status"]), "data": result["data"],
            "fields_left_out": bool(result["fields_left_out"]), "label": str(result["label"]),
        }  # fmt: skip
    if capability == "voice_session":  # how long it was used; never a word of it
        return {"turns": int(result["turns"]), "ended": str(result["ended"])}
    if capability == "generate_embeddings":  # vectors of the caller's own text only
        return {
            "model": str(result["model"]),
            "dimensions": int(result["dimensions"]),
            "vectors": [[float(x) for x in v] for v in result["vectors"][:16]],
        }
    if capability == IMAGE_CAPABILITY:
        return {
            "artifact_id": str(result["artifact_id"]),
            "task": str(result["task"]),
            "caption": str(result["caption"])[:300],
            "objects": list[JsonValue]([str(o)[:40] for o in result.get("objects", [])][:10]),
            "has_visible_text": bool(result["has_visible_text"]),
        }
    return {"value": int(result["value"])}


DIRECT_LISTINGS = frozenset(
    {"list_collections", "query_knowledge_graph", "list_agents", "list_workflows"}
)
"""Direct tools the extended planner may call (ADR-0058)."""


def _public_ask(result: dict[str, Any]) -> Payload:
    """Rebuild an ask result field by field from what the handler stored (closed schema)."""

    def release(r: dict[str, Any]) -> Payload:
        value, receipt = r["result"], r["release"]
        boolean = receipt["format"] == "boolean"
        result: dict[str, JsonValue] = {
            "department": str(value["department"]),
            "field": str(value["field"]),
            "operation": str(value["operation"]),
        }
        if boolean:
            result |= {
                "comparison": str(value["comparison"]),
                "threshold": int(value["threshold"]),
                "holds": bool(value["holds"]),
            }
        else:
            result["value"] = int(value["value"])
        return {
            "status": "succeeded",
            "result": result,
            "release": {
                "format": "boolean" if boolean else "aggregate",
                "policy_id": str(receipt["policy_id"]),
                "receipt_id": None if receipt["receipt_id"] is None else str(receipt["receipt_id"]),
            },
        }

    def step_result(r: dict[str, Any]) -> Payload:
        capability, output = str(r["capability"]), dict(r["output"])
        if capability == "list_artifacts":  # a direct call's payload, already in its shape
            return {
                "capability": capability,
                "output": {"artifacts": list(output["artifacts"])[:100]},
            }
        if capability == "list_documents":
            return {
                "capability": capability,
                "output": {"documents": list(output["documents"])[:200]},
            }
        if capability in DIRECT_LISTINGS:  # likewise; the egress check validates every field
            return {"capability": capability, "output": output}
        return {"capability": capability, "output": _shape(capability, output)}

    answer = result.get("answer")
    intent = result.get("intent")
    pcad = result.get("pcad") or {}
    started: list[JsonValue] = [
        {
            "capability": str(s["capability"])[:64],
            "state": "started" if s["state"] == "started" else "needs_approval",
            "job_id": None if s["job_id"] is None else str(s["job_id"]),
            "review_id": None if s["review_id"] is None else str(s["review_id"])[:64],
        }
        for s in result.get("started", [])[:2]
    ]
    chosen = str(pcad.get("chosen", "planned"))
    # Every list and string is capped here to the declared schema (R06); the gateway's egress
    # check then validates the whole result again before it leaves.
    return {
        "intent": str(intent) if intent in ASK_INTENTS else None,
        "rejection": None if result.get("rejection") is None else str(result["rejection"])[:64],
        "answer": None if answer is None else str(answer)[:600],
        "grounded": bool(result.get("grounded", False)),
        "steps": [
            {
                "capability": str(s["capability"])[:64],
                "outcome": str(s["outcome"]) if s["outcome"] in ASK_OUTCOMES else "INTERNAL_ERROR",
            }
            for s in result.get("steps", [])[:ASK_MAX_STEPS]
        ],
        "releases": [release(r) for r in result.get("releases", [])[:ASK_MAX_RELEASES]],
        "capabilities": [str(c)[:64] for c in result.get("capabilities", [])[:ASK_MAX_LISTED]],
        "pcad": {
            "candidates": max(int(pcad.get("candidates", 1)), 1),
            "feasible": max(int(pcad.get("feasible", 0)), 0),
            "chosen": chosen if chosen in {"planned", "predicate"} else "planned",
        },
        "results": [
            step_result(r)
            for r in result.get("results", [])[:ASK_MAX_RESULTS]
            if r.get("capability") in ASK_STEP_RESULTS
        ],
        **({"started": started} if started else {}),
    }


APPROVED_ATTEMPTS = 20
"""How many jobs one approval may start before one of them binds it; then it needs a new one."""


def _not_yours() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


class JobTools:
    def __init__(
        self,
        store: PostgresJobStore,
        *,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        poll_seconds: float = 0.25,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self.store = store
        self._artifacts = artifacts
        self._sleep = sleep
        self._monotonic = monotonic
        self._poll = poll_seconds
        self._permits: Permits | None = None
        self.owner_is_live: Callable[[TrustedContext, Job], bool] | None = None
        """Set by the gateway: whether the registry still knows the caller, the client and the
        job's grant as valid at this moment (a call may have waited for its job)."""
        self.reads_repository: Callable[[TrustedContext, str], bool] = lambda ctx, name: False
        """Set where a coder exists: whether the caller may read a repository's code now. A
        stored coder result holds a diff and test output, so it follows that permission."""
        self.waits_for_start: Callable[[str], bool] = lambda job_id: False
        """Set by the gateway from the lifecycle: whether a job's model is still starting."""
        self.video_resolutions: tuple[str, ...] = ("480p",)
        """Set by the gateway from ``PEL_VIDEO_ALLOW_720P`` (W3, ADR-0038)."""

    def _status(self, job: Job) -> Payload:
        shown: Payload = {
            "job_id": job.id, "state": job.state.value, "attempts": job.real_attempts,
        }  # fmt: skip
        if job.state is JobState.RUNNING and self.waits_for_start(job.id):
            shown["waiting_for"] = "model_start"  # minutes, not a stuck job
        return shown

    def _video_allowed(self, resolution: str) -> None:
        if resolution not in self.video_resolutions:
            raise PelError(ErrorCode.INCOMPATIBLE, ReasonCode.INVALID_INPUT)

    def bind_permits(self, permits: Permits) -> None:
        """Set by GatewayService, which owns the policy: until then no stored result is
        released (remediation S1)."""
        self._permits = permits

    def _still_permitted(self, ctx: TrustedContext, job: Job) -> bool:
        """A stored result is released again only under the grant it was produced under, while
        that grant is live, and while the caller is still permitted the job's own tool and every
        tool whose output the result carries (invariant 2: revocation and expiry apply to
        releases, not only to running work)."""
        permits = self._permits
        if permits is None:
            return False
        if job.grant_id is not None and ctx.grant_id != job.grant_id:
            return False  # revoked, expired or replaced: the identity carries the live one only
        if permits(ctx, JOB_POLICY_NAMES.get(job.capability, job.capability)) is not True:
            return False
        if not all(permits(ctx, name) is not False for name in _carried(job)):
            return False
        repository = (job.result or {}).get("repository")
        if (job.capability == "run_agent" and repository is not None
                and not self.reads_repository(ctx, str(repository))):  # fmt: skip
            return False
        return self.owner_is_live is None or self.owner_is_live(ctx, job)

    def unfinished_text(
        self, ctx: TrustedContext, job_id: str, texts: LiveTexts, record: Callable[[], None]
    ) -> str | None:
        """The caller's own text while it is being written (ADR-0063): the same checks as for the
        finished result, at every reading. Only ``generate_text``: nothing that carries private
        figures, documents or a planner's steps is ever shown before its release."""
        job = self.store.get_for_owner(ctx, job_id)
        if job is None:
            raise _not_yours()
        if job.capability != TEXT_CAPABILITY or job.state is not JobState.RUNNING:
            return None
        if not self._still_permitted(ctx, job):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)
        text = texts.read(job.id)
        if text is not None:
            texts.audit_once(job.id, record)
        return text

    def _released(self, ctx: TrustedContext, job: Job) -> dict[str, Any]:
        """The only way a finished job's result leaves: authorized at this moment, whichever
        call found the job (fetching it, waiting for it, or repeating the call)."""
        if not self._still_permitted(ctx, job):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)
        return _public_result(job)

    def generate_text(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a generation job, then wait briefly for it. The backend is chosen server-side
        (F2): the caller may only prefer speed over the default model."""
        request = parse_arguments(
            GenerateTextRequest, arguments, max_bytes=GENERATE_TEXT_ARGUMENT_BYTES
        )
        job_request: dict[str, Any] = {"prompt": request.prompt, "max_tokens": request.max_tokens}
        if request.preference == "speed":  # absent means quality, as for every earlier job
            job_request["preference"] = "speed"
        return self._submit_and_wait(
            ctx,
            TEXT_CAPABILITY,
            job_request,
            request.idempotency_key,
            request.wait_seconds,
        )

    def generate_structured_output(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a structured answer (ADR-0047). A schema outside the subset is refused here."""
        request = parse_arguments(
            StructuredRequest, arguments, max_bytes=GENERATE_TEXT_ARGUMENT_BYTES + 48_000
        )
        try:
            read_schema(request.json_schema)
        except SchemaRefused:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        return self._submit_and_wait(
            ctx, "generate_structured_output",
            {"prompt": request.prompt, "json_schema": request.json_schema,
             "max_tokens": request.max_tokens},
            request.idempotency_key, request.wait_seconds,
        )  # fmt: skip

    def submit_job(
        self,
        ctx: TrustedContext,
        capability: str,
        arguments: dict[str, Any],
        wait_seconds: int,
        *,
        idempotency_key: str | None = None,
        side_effect: str = "none",
    ) -> Payload:
        """Queue a job for one of the adapter-backed capabilities and wait briefly for it. A job
        with a side effect is never attempted twice."""
        return self._submit_and_wait(
            ctx, capability, arguments, idempotency_key, wait_seconds, side_effect
        )

    def submit_approved(
        self, ctx: TrustedContext, capability: str, arguments: dict[str, Any], wait_seconds: int,
        *, side_effect: str, key: str,
    ) -> Payload:  # fmt: skip
        """Queue the one job of an approved action. Call it only while the approval is unused.

        A repeated call finds the same job. If that job ended without ever binding the approval
        to itself (its worker was lost, it was refused or cancelled first), it did nothing, and a
        new one takes its place. The action still happens at most once: a job binds the approval
        to itself, atomically, before it acts (``ApprovalStore.consume``)."""
        for attempt in range(1, APPROVED_ATTEMPTS + 1):
            wanted = key if attempt == 1 else f"{key}_{attempt}"
            earlier = self.store.with_key(ctx, wanted)
            if earlier is None or not earlier.terminal:
                break
        return self._submit_and_wait(ctx, capability, arguments, wanted, wait_seconds, side_effect)

    def cancel(self, ctx: TrustedContext, job_id: str) -> None:
        self.store.request_cancel(ctx, job_id)

    def wait_for(self, ctx: TrustedContext, job_id: str, wait_seconds: int) -> Payload:
        job = self.store.get_for_owner(ctx, job_id)
        if job is None:
            raise _not_yours()
        return self._wait(ctx, job, wait_seconds)

    def _submit_and_wait(
        self,
        ctx: TrustedContext,
        capability: str,
        arguments: dict[str, Any],
        idempotency_key: str | None,
        wait_seconds: int,
        side_effect: str = "none",
    ) -> Payload:
        try:
            job = self.store.submit(
                ctx,
                capability,
                arguments,
                side_effect=side_effect,
                idempotency_key=idempotency_key,
                max_attempts=2,
            )
        except JobConflict:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        except JobRefused:
            raise PelError(ErrorCode.RESOURCE_QUEUED, ReasonCode.QUOTA_EXCEEDED) from None
        return self._wait(ctx, job, wait_seconds)

    def _wait(self, ctx: TrustedContext, job: Job, wait_seconds: int) -> Payload:
        deadline = self._monotonic() + wait_seconds
        while not job.terminal and self._monotonic() < deadline:
            self._sleep(self._poll)
            latest = self.store.get_for_owner(ctx, job.id)
            if latest is None:
                raise _not_yours()
            job = latest
        payload = self._status(job)
        if job.state is JobState.SUCCEEDED and job.result is not None:
            # Not always this call's own work: a repeated key or an identical request finds an
            # earlier job, perhaps of a grant that has ended since.
            payload["result"] = self._released(ctx, job)
        elif job.terminal and job.error_code:
            code = job.error_code
            payload["error_code"] = code if _SAFE_CODE.fullmatch(code) else "failed"
        return payload

    def generate_image(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue an image generation from the reviewed template; the caller never sends a graph."""
        request = parse_arguments(GenerateImageRequest, arguments, max_bytes=6_000)
        parameters = request.model_dump(exclude={"wait_seconds"})
        return self._submit_and_wait(ctx, "generate_image", parameters, None, request.wait_seconds)

    def generate_video(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a text-to-video job (W3): typed choices into the reviewed Wan 2.2 template."""
        request = parse_arguments(GenerateVideoRequest, arguments, max_bytes=6_000)
        self._video_allowed(request.resolution)
        parameters = request.model_dump(exclude={"wait_seconds"}, exclude_none=True)
        return self._submit_and_wait(ctx, "generate_video", parameters, None, request.wait_seconds)

    def generate_video_from_image(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue an image-to-video job (W3) from one of the caller's own stored PNG images."""
        request = parse_arguments(GenerateVideoFromImageRequest, arguments, max_bytes=6_000)
        self._video_allowed(request.resolution)
        if self._artifacts is not None:
            record = self._artifacts.describe(ctx, request.artifact_id)
            if record is None or record.media_type != "image/png":
                raise _not_yours()  # someone else's image looks like none
        parameters = request.model_dump(exclude={"wait_seconds"}, exclude_none=True)
        return self._submit_and_wait(
            ctx, "generate_video_from_image", parameters, None, request.wait_seconds
        )

    def list_video_workflows(self, ctx: TrustedContext, arguments: Any) -> Payload:
        parse_arguments(_NoArguments, arguments)
        from pel_core.registry.video import video_listing

        listing: Payload = video_listing(self.video_resolutions)
        return listing

    def analyze_image(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a vision job over one of the caller's own PNG artifacts."""
        request = parse_arguments(AnalyzeImageRequest, arguments)
        if self._artifacts is not None:
            record = self._artifacts.describe(ctx, request.artifact_id)
            if record is None or record.media_type != "image/png":
                raise _not_yours()  # someone else's handle reads like a missing one
        return self._submit_and_wait(
            ctx,
            IMAGE_CAPABILITY,
            {"artifact_id": request.artifact_id, "task": request.task},
            None,
            request.wait_seconds,
        )

    def analyze_document(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a reading of one of the caller's own stored files (F1, ADR-0033)."""
        request = parse_arguments(AnalyzeDocumentRequest, arguments)
        if self._artifacts is not None:
            record = self._artifacts.describe(ctx, request.artifact_id)
            if record is None or record.media_type not in READABLE:
                raise _not_yours()  # someone else's handle reads like a missing one
        return self._submit_and_wait(
            ctx, "analyze_document", {"artifact_id": request.artifact_id}, None,
            request.wait_seconds,
        )  # fmt: skip

    def generate_embeddings(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue embeddings of the caller's own text (never of anything stored here)."""
        request = parse_arguments(EmbeddingsRequest, arguments, max_bytes=200_000)
        return self._submit_and_wait(
            ctx, "generate_embeddings",
            {"texts": list(request.texts), "purpose": request.purpose}, None,
            request.wait_seconds,
        )  # fmt: skip

    def ask(self, ctx: TrustedContext, arguments: Any) -> Payload:
        """Queue a planning job, then wait briefly for it (the planner may need a cold start)."""
        request = parse_arguments(AskRequest, arguments, max_bytes=ASK_ARGUMENT_BYTES)
        return self._submit_and_wait(
            ctx,
            ASK_CAPABILITY,
            {"request": request.request},
            request.idempotency_key,
            request.wait_seconds,
        )

    def submit_mock_task(self, ctx: TrustedContext, arguments: Any) -> Payload:
        request = parse_arguments(MockTaskRequest, arguments)
        try:
            job = self.store.submit(
                ctx,
                MOCK_CAPABILITY,
                {"duration_ms": request.duration_ms, "value": request.value},
                side_effect="none",
                idempotency_key=request.idempotency_key,
            )
        except JobConflict:
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT) from None
        except JobRefused:
            raise PelError(ErrorCode.RESOURCE_QUEUED, ReasonCode.QUOTA_EXCEEDED) from None
        return self._status(job)

    def get_job_status(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.get_for_owner(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        return self._status(job)

    def cancel_job(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.request_cancel(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        return self._status(job)

    def get_job_result(self, ctx: TrustedContext, arguments: Any) -> Payload:
        job = self.store.get_for_owner(ctx, parse_arguments(JobRef, arguments).job_id)
        if job is None:
            raise _not_yours()
        if job.purged_at is not None:
            raise PelError(ErrorCode.RESULT_EXPIRED, ReasonCode.RESULT_UNAVAILABLE)
        if not self._still_permitted(ctx, job):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)
        if job.state is not JobState.SUCCEEDED or job.result is None:
            raise PelError(
                _UNFINISHED_RESULT.get(job.state, ErrorCode.INTERNAL_ERROR),
                ReasonCode.RESULT_UNAVAILABLE,
            )
        return {
            "job_id": job.id,
            "state": job.state.value,
            "result": self._released(ctx, job),
        }
