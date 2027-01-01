"""Serve the gateway (with the managed viewer and the workspace) and the operator console for the
browser tests.

    uv run python tools/browser_harness.py <fixture.json>

Seeds synthetic data through the real paths (artifacts stored through the MCP gateway as
analyst-a; approval requests as the gateway would record them), writes their ids to
<fixture.json>, prints READY and serves until it is stopped. Synthetic identities and data only;
loopback only; needs ``make stack-up``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from array import array
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from sqlalchemy import text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.applications import register_app, revoke_app, set_app_scopes
from pel_core.cli import issue_grant, revoke_grant
from pel_core.clock import utc_now
from pel_core.console.server import build_console
from pel_core.db.engine import make_engine
from pel_core.gateway.app import build_real_gateway
from pel_core.media import build_wav, check_wav
from pel_core.settings import Settings
from pel_core.speech.engine import Spoken, Transcript

ROOT = Path(__file__).resolve().parents[1]
HOSTILE = "<script>alert('xss')</script><img src=x onerror=alert(1)>"
PNG = base64.b64decode(  # 2x2 red: tests/pngtools.solid(2, 2, (200, 30, 30))
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGM4IScHRAwQCgAfJgQRoo8irwAAAABJRU5ErkJggg=="
)


def _serve(app: Any, port: int) -> uvicorn.Server:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.monotonic() + 20
    while not server.started:
        if time.monotonic() > deadline:
            raise SystemExit(f"server on {port} did not start")
        time.sleep(0.05)
    return server


VISION_LOCK = {
    "qwen4:35b-a3b": {"manifest_sha256": "a" * 64, "layers": {"model": "x", "projector": "y"}},
    "nomic-embed-text:latest": {"manifest_sha256": "b" * 64, "layers": {"model": "z"}},
}
GRAPH_TRIPLES = [
    {"subject": "Maria Lopez", "subject_kind": "person", "predicate": "works for",
     "object": "Acme Corp", "object_kind": "organization"},
    {"subject": "Acme Corp", "subject_kind": "organization", "predicate": "located in",
     "object": "Lisbon", "object_kind": "place"},
    {"subject": "Acme Corp", "subject_kind": "organization", "predicate": "owns",
     "object": "Atlantis", "object_kind": "place"},  # invented: the evidence check drops it
    {"subject": "Maria Lopez", "subject_kind": "person", "predicate": "located in",
     "object": "Lisbon", "object_kind": "place"},  # both named, nowhere stated: dropped (ADR-0046)
]  # fmt: skip
"""W3: the triples the stand-in proposes for a chunk naming Maria Lopez."""


def _embed(text: str) -> list[float]:
    """Word-overlap embeddings (as the document services tests): enough to rank synthetic text."""
    vector = [0.0] * 768
    for word in re.findall(r"[a-z0-9]+", text.lower().split(": ", 1)[-1]):
        vector[int(hashlib.md5(word.encode()).hexdigest(), 16) % 768] += 1.0  # noqa: S324
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


OBSERVATION = {"caption": "A test pattern on the screen.", "objects": ["pattern"],
               "has_visible_text": False, "answer": "No cup is visible."}  # fmt: skip


TEXT_ANSWER = (
    "## Synthetic summary\n\nThe **total** is `42`.\n\n| Item | Count |\n|---|---|\n"
    "| apples | 3 |\n| pears | 4 |\n\n```python\nprint(42)\n```\n\n"
    "<img src=x onerror=\"document.title='pwned'\"> [a link](https://example.invalid/x)"
)
"""The harness's text answer (W2): Markdown the workspace renders, plus markup and a link it
must show as plain text (never HTML, never a request to another site)."""


#: What the stand-in suggests for a message: the real model's choice is checked on the Spark
#: (``bench/chat_questions.toml``); the page's handling of each kind of choice is checked here.
SUGGESTIONS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("what am i allowed", "get_my_permissions", {}),
    ("paper boat", "generate_image", {"prompt": "a paper boat on a calm lake"}),
    ("make a collection", "create_collection", {"name": "Trips"}),
    ("delete a file", "delete_artifact", {}),
    ("no such tool", "run_shell", {"command": "id"}),
)


def _suggest(question: str) -> dict[str, Any]:
    newest = question.rsplit("[Latest message]", 1)[-1].lower()
    for words, tool, arguments in SUGGESTIONS:
        if words in newest:
            pairs = [{"name": k, "value": v} for k, v in arguments.items()]
            return {"tool": tool, "arguments": pairs}
    return {"tool": "talk", "arguments": []}


def _fake_vision(request: httpx2.Request) -> httpx2.Response:
    """A stand-in for MCP-PEL's Ollama in the browser tests: every frame (live vision, E4) gets
    one fixed observation, every text chat (W2) one fixed Markdown answer; it keeps nothing."""
    if request.url.path == "/api/version":
        return httpx2.Response(200, json={"version": "0.40.25"})
    if request.url.path == "/api/tags":
        models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in VISION_LOCK.items()]
        return httpx2.Response(200, json={"models": models})
    sent = json.loads(request.content or b"{}")
    if request.url.path == "/api/embed":
        return httpx2.Response(200, json={"embeddings": [_embed(t) for t in sent["input"]]})
    shape = sent.get("format")
    required = shape.get("required", []) if isinstance(shape, dict) else []
    said = " ".join(str(m.get("content", "")) for m in sent.get("messages", []))
    if required == ["tool", "arguments"]:  # the chat's tool suggestion (ADR-0060)
        answer = json.dumps(_suggest(str(sent["messages"][-1].get("content", ""))))
    elif "triples" in required:  # W3: knowledge graph extraction
        answer = json.dumps({"triples": GRAPH_TRIPLES if "Maria Lopez" in said else []})
    elif "citations" in required:  # cited answers (documents and graphs)
        answer = json.dumps({"answer": "Maria Lopez works for Acme Corp [1].", "citations": [1]})
    elif "points" in required and "relation" in json.dumps(shape):  # a comparison (ADR-0056)
        answer = json.dumps({"points": [{"topic": "Hotel limit", "relation": "different",
                                         "statements": [
            {"document": 1, "text": "The hotel limit is 180 euros.", "citations": [1]},
            {"document": 2, "text": "The hotel limit is 150 euros.", "citations": [2]},
        ]}]})  # fmt: skip
    elif "points" in required:  # a summary: the second point is not in the text and is dropped
        answer = json.dumps({"points": [
            {"text": "The hotel limit is 180 euros per night.", "citations": [1]},
            {"text": "The hotel limit is 999 euros per night.", "citations": [1]}]})  # fmt: skip
    elif "records" in required or "vendor" in required:  # structured output (ADR-0047)
        rows = [
            {"vendor": "Synthetic <b>Oy</b>", "total": 42, "paid": True},
            {"vendor": "Example Ltd", "total": 7, "paid": None},
        ]
        answer = json.dumps({"records": rows} if "records" in required else rows[0])
    elif "scanned page" in said:  # a photo of a page (ADR-0049)
        answer = "INVOICE 42"
    elif "picture from a video" in said:  # recorded video (ADR-0051)
        answer = "Synthetic: a coloured test card."
    elif any(m.get("images") for m in sent.get("messages", [])):
        answer = json.dumps(OBSERVATION)
    else:
        answer = TEXT_ANSWER
    lines = [{"message": {"content": answer}, "done": False},
             {"message": {"content": ""}, "done": True, "eval_count": 5}]  # fmt: skip
    return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


class _Speech:
    """A stand-in for the local speech models (A1): any recording says the same words, and any
    text becomes a short tone. The page, the session and the message path are the real ones."""

    def transcribe(self, wav: bytes, should_cancel: Any) -> Transcript:
        seconds = check_wav(wav)[1].seconds
        return Transcript("Synthetic: summarise my fruit", round(seconds, 1), False)

    def speak(self, text: str, voice: str, speed_percent: int, should_cancel: Any) -> Spoken:
        wave = (int(3000 * math.sin(i / 6)) for i in range(24_000 * 3))
        return Spoken(build_wav(array("h", wave).tobytes(), 24_000), 3.0)


def _vision_adapter() -> OllamaAdapter:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    return OllamaAdapter(
        lock=VISION_LOCK, transport=httpx2.MockTransport(_fake_vision), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip


def _mcp(url: str, token: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}  # fmt: skip
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    response = httpx2.post(url, json=body, timeout=30, headers=headers)
    result: dict[str, Any] = response.json()["result"]
    if result.get("isError"):
        raise SystemExit(f"{name} failed: {result}")
    return dict(result["structuredContent"])


SAMPLE_APP = "pel-app-sample"
SAMPLE_REDIRECT = "http://127.0.0.1:8912/callback"
SAMPLE_SCOPES = (
    "conversations:read", "conversations:write", "document_search:read", "document_search:write",
    "jobs:read", "jobs:write", "local_inference:write", "private_files:read",
    "private_files:write", "self_service:read",
)  # fmt: skip


def _register_sample_app(migrator: Any) -> None:
    """The sample application (examples/application_client), registered as its README says and
    live again if an earlier run revoked it; only ``pel_migrator`` can undo a revocation."""
    with migrator.begin() as db:
        known = db.execute(text(
            "UPDATE pel.clients SET revoked_at = NULL WHERE client_id = :c RETURNING 1"
        ), {"c": SAMPLE_APP}).first()  # fmt: skip
    if known is None:
        register_app(migrator, SAMPLE_APP, "tenant-synth-a", SAMPLE_SCOPES)
    set_app_scopes(migrator, SAMPLE_APP, SAMPLE_SCOPES)
    setup = [sys.executable, str(ROOT / "tools" / "keycloak_setup.py"), "app", SAMPLE_APP]
    subprocess.run(  # noqa: S603 - this repository's own tool with fixed arguments
        [*setup, "--redirect", SAMPLE_REDIRECT], check=True, stdout=subprocess.DEVNULL, timeout=60
    )


def main() -> int:
    fixture_path = Path(sys.argv[1])
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    settings = Settings.from_operator_file().model_copy(
        update={
            "enable_viewer": True,
            "enable_live_vision": True,
            "enable_workspace": True,
            "enable_documents": True,  # W3: the Knowledge screen
            "enable_app_api": True,  # AP4: the sample application signs in and calls it
            "enable_speech": True,  # A1: voice in a conversation and sound files
            "enable_automation": True,  # N1: browser tasks on the simulated target
            "enable_mock_jobs": True,  # its job steps use the test job, never a model
            "policy_dir": ROOT / "policies",
        }
    )
    identities = json.loads((settings.secrets_dir / "dev-identities.json").read_text())
    gateway = build_real_gateway(settings, adapters={"ollama": _vision_adapter()},
                                 speech=_Speech())  # fmt: skip
    gateway.start_worker(poll_seconds=0.2)  # runs the live vision session job
    console = build_console(settings)
    servers = [_serve(gateway.app, settings.port)]

    token = httpx2.post(identities["token_endpoint"], data={
        "grant_type": "password", "client_id": "pel-test-runner",
        "client_secret": identities["clients"]["pel-test-runner"]["secret"],
        "username": "analyst-a", "password": identities["passwords"]["analyst-a"],
        "scope": "openid"}).json()["access_token"]  # fmt: skip
    image = _mcp(f"http://127.0.0.1:{settings.port}/mcp", token, "store_artifact", {
        "media_type": "image/png", "content_base64": base64.b64encode(PNG).decode()})  # fmt: skip
    hostile = _mcp(f"http://127.0.0.1:{settings.port}/mcp", token, "store_artifact", {
        "media_type": "text/plain",
        "content_base64": base64.b64encode(HOSTILE.encode()).decode()})  # fmt: skip

    # The viewer tests expect the synthetic employee to own no file. Clear what an earlier run
    # (or a services test that stopped half-way) left, through MCP as that person.
    employee = httpx2.post(identities["token_endpoint"], data={
        "grant_type": "password", "client_id": "pel-test-runner",
        "client_secret": identities["clients"]["pel-test-runner"]["secret"],
        "username": "employee-a", "password": identities["passwords"]["employee-a"],
        "scope": "openid"}).json()["access_token"]  # fmt: skip
    mcp = f"http://127.0.0.1:{settings.port}/mcp"
    for left in _mcp(mcp, employee, "list_artifacts", {})["artifacts"]:
        _mcp(mcp, employee, "delete_artifact", {"artifact_id": left["artifact_id"]})

    # Graphs of earlier test runs share the synthetic names and would come first in an answer.
    for old in _mcp(mcp, token, "query_knowledge_graph", {})["graphs"]:
        _mcp(mcp, token, "delete_document", {"document_id": old["document_id"]})

    for group in _mcp(mcp, token, "list_collections", {})["collections"]:
        _mcp(mcp, token, "delete_collection", {"collection_id": group["collection_id"]})

    # A harness stopped by the previous run may have left its live session unfinished (running
    # until its lease runs out, holding the vision pool's one slot): settle the synthetic
    # people's leftovers first, so this run's session is the one that runs.
    settle = make_engine(settings, "migrator", pool_size=1)
    with settle.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE capability IN ('vision_session', 'voice_session', 'execute_browser_task') "
            "AND user_id IN ('user-analyst-a', 'user-employee-a') AND state NOT IN "
            "('succeeded', 'failed', 'canceled', 'timed_out')"))  # fmt: skip
    settle.dispose()
    vision = _mcp(f"http://127.0.0.1:{settings.port}/mcp", token, "start_vision_session",
                  {"focus": "Is there a cup?", "interval_seconds": 0.5, "minutes": 10})  # fmt: skip

    migrator = make_engine(settings, "migrator", pool_size=1)
    approvals = {}
    now = utc_now()
    with migrator.begin() as db:
        for key, scope in (("plain", {"workflow": "department_brief_reviewed_v1"}),
                           ("hostile", {"workflow": HOSTILE})):  # fmt: skip
            approval_id = f"apr-{secrets.token_hex(16)}"
            db.execute(text(
                "INSERT INTO pel.approvals (id, tenant_id, user_id, plan_digest, scope, "
                "requested_at, expires_at) VALUES (:id, 'tenant-synth-a', 'user-analyst-a', :d, "
                "CAST(:s AS jsonb), :now, :until)"
            ), {"id": approval_id, "d": secrets.token_hex(32), "s": json.dumps(scope),
                "now": now, "until": now + timedelta(minutes=30)})  # fmt: skip
            approvals[key] = approval_id
    # The HR managed view: an hr_case grant for the synthetic HR administrator, as the owner
    # would issue it with pelctl; revoked when the harness stops.
    with migrator.begin() as db:  # what an earlier harness that was killed did not revoke
        db.execute(text("UPDATE pel.grants SET revoked_at = now() WHERE revoked_at IS NULL "
                        "AND approved_by = 'pelctl:browser-harness'"))  # fmt: skip
    _register_sample_app(migrator)
    hr_grant = issue_grant(migrator, "user-hr-admin-a", "hr_case", 30, "browser-harness")

    fixture_path.write_text(json.dumps({
        "console": f"http://127.0.0.1:{settings.console_port}",
        "viewer": f"http://127.0.0.1:{settings.port}/viewer",
        "workspace": f"http://127.0.0.1:{settings.port}/workspace",
        "image": image["artifact_id"], "hostile_text": hostile["artifact_id"],
        "approval": approvals["plain"], "hostile_approval": approvals["hostile"],
        "hostile": HOSTILE, "vision_session": vision["session_id"],
        "issuer": str(settings.issuer_url).rstrip("/"),
    }))  # fmt: skip
    # The browser tests start when the console answers: only now is everything above ready.
    servers.append(_serve(console.app, settings.console_port))
    print("READY", flush=True)

    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    stopped.wait()
    for server in servers:
        server.should_exit = True
    time.sleep(0.5)
    gateway.close()
    console.close()
    revoke_grant(migrator, hr_grant)
    revoke_app(migrator, SAMPLE_APP)  # registered but unusable between runs
    migrator.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
