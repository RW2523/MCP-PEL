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
import json
import secrets
import signal
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import uvicorn
from sqlalchemy import text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import issue_grant, revoke_grant
from pel_core.clock import utc_now
from pel_core.console.server import build_console
from pel_core.db.engine import make_engine
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings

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
}
OBSERVATION = {"caption": "A test pattern on the screen.", "objects": ["pattern"],
               "has_visible_text": False, "answer": "No cup is visible."}  # fmt: skip


TEXT_ANSWER = (
    "## Synthetic summary\n\nThe **total** is `42`.\n\n| Item | Count |\n|---|---|\n"
    "| apples | 3 |\n| pears | 4 |\n\n```python\nprint(42)\n```\n\n"
    "<img src=x onerror=\"document.title='pwned'\"> [a link](https://example.invalid/x)"
)
"""The harness's text answer (W2): Markdown the workspace renders, plus markup and a link it
must show as plain text (never HTML, never a request to another site)."""


def _fake_vision(request: httpx2.Request) -> httpx2.Response:
    """A stand-in for MCP-PEL's Ollama in the browser tests: every frame (live vision, E4) gets
    one fixed observation, every text chat (W2) one fixed Markdown answer; it keeps nothing."""
    if request.url.path == "/api/version":
        return httpx2.Response(200, json={"version": "0.40.25"})
    if request.url.path == "/api/tags":
        models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in VISION_LOCK.items()]
        return httpx2.Response(200, json={"models": models})
    sent = json.loads(request.content or b"{}")
    seen = any(m.get("images") for m in sent.get("messages", []))
    answer = json.dumps(OBSERVATION) if seen else TEXT_ANSWER
    lines = [{"message": {"content": answer}, "done": False},
             {"message": {"content": ""}, "done": True, "eval_count": 5}]  # fmt: skip
    return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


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


def main() -> int:
    fixture_path = Path(sys.argv[1])
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    settings = Settings.from_operator_file().model_copy(
        update={
            "enable_viewer": True,
            "enable_live_vision": True,
            "enable_workspace": True,
            "policy_dir": ROOT / "policies",
        }
    )
    identities = json.loads((settings.secrets_dir / "dev-identities.json").read_text())
    gateway = build_real_gateway(settings, adapters={"ollama": _vision_adapter()})
    gateway.start_worker(poll_seconds=0.2)  # runs the live vision session job
    console = build_console(settings)
    servers = [_serve(gateway.app, settings.port), _serve(console.app, settings.console_port)]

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

    # A harness stopped by the previous run may have left its live session unfinished (running
    # until its lease runs out, holding the vision pool's one slot): settle the synthetic
    # analyst's leftovers first, so this run's session is the one that runs.
    settle = make_engine(settings, "migrator", pool_size=1)
    with settle.begin() as db:
        db.execute(text(
            "UPDATE pel.jobs SET state = 'canceled', lease_owner = NULL, lease_expires_at = NULL "
            "WHERE capability = 'vision_session' AND user_id = 'user-analyst-a' AND state NOT IN "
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
    hr_grant = issue_grant(migrator, "user-hr-admin-a", "hr_case", 30, "browser-harness")

    fixture_path.write_text(json.dumps({
        "console": f"http://127.0.0.1:{settings.console_port}",
        "viewer": f"http://127.0.0.1:{settings.port}/viewer",
        "workspace": f"http://127.0.0.1:{settings.port}/workspace",
        "image": image["artifact_id"], "hostile_text": hostile["artifact_id"],
        "approval": approvals["plain"], "hostile_approval": approvals["hostile"],
        "hostile": HOSTILE, "vision_session": vision["session_id"],
    }))  # fmt: skip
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
    migrator.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
