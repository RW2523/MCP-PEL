"""W1 workspace pieces without the stack (ADR-0035): the request budget, browser labels, a
person's own sessions, closed preferences, the service worker's caching rules and the manifest."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pel_core.web.session import Session, SessionStore, device_label
from pel_core.workspace.app import PAGE_HEADERS, RateLimit
from pel_core.workspace.preferences import MemoryPreferences, Preferences

REPO = Path(__file__).resolve().parents[2]
PUBLIC = REPO / "console" / "public"


def test_the_budget_allows_a_burst_then_refills() -> None:
    now = [0.0]
    rate = RateLimit(per_second=10, burst=5, monotonic=lambda: now[0])
    assert [rate.allow("a") for _ in range(6)] == [True] * 5 + [False]
    assert rate.allow("b")  # another session has its own budget
    now[0] += 0.1
    assert rate.allow("a")
    assert not rate.allow("a")


MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 15_2) AppleWebKit/605.1.15 Version/18.2 "
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 "
ANDROID = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/131.0 Mobile "
WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36 "


@pytest.mark.parametrize(("agent", "label"), [
    (MAC + "Safari/605.1.15", "Safari on macOS"),
    (IPHONE + "Safari/604.1", "Safari on iOS"),
    (ANDROID + "Safari/537.36", "Chrome on Android"),
    (WINDOWS + "Edg/131.0", "Edge on Windows"),
    ("<script>alert(1)</script>", "Browser"),
    (None, "Browser"),
])  # fmt: skip
def test_a_browser_is_named_with_fixed_words_only(agent: str | None, label: str) -> None:
    assert device_label(agent) == label


def store() -> SessionStore:
    return SessionStore(oidc=Any, verifier=Any, resolver=Any)  # type: ignore[arg-type]


def add(sessions: SessionStore, user: str, created: float) -> Session:
    session = Session(
        id=f"cookie-{user}-{created}",
        csrf="c",
        access_token="t",  # noqa: S106 - a test stand-in
        refresh_token=None,
        access_expires=1e12,
        created=created,
        last_seen=created,
        user_id=user,
    )
    sessions._sessions[session.id] = session
    return session


def test_a_person_lists_and_ends_only_their_own_sessions() -> None:
    sessions = store()
    sessions.monotonic = lambda: 10.0
    first, second = add(sessions, "u1", 1.0), add(sessions, "u1", 2.0)
    theirs = add(sessions, "u2", 3.0)
    assert [s.id for s in sessions.of_user("u1")] == [second.id, first.id]
    assert first.handle != first.id
    assert not sessions.end_handle("u2", first.handle)  # someone else's: ends nothing
    assert sessions.end_handle("u1", first.handle)
    assert not sessions.end_handle("u1", first.handle)
    add(sessions, "u1", 4.0)
    assert sessions.end_others("u1", keep=second.id) == 1
    assert [s.id for s in sessions.of_user("u1")] == [second.id]
    assert [s.id for s in sessions.of_user("u2")] == [theirs.id]
    assert sessions.of_user("") == []


def test_preferences_are_closed_choices() -> None:
    for bad in ({"theme": "neon"}, {"text_preference": "cloud"}, {"role": "admin"},
                {"reduce_motion": "yes please"}):  # fmt: skip
        with pytest.raises(ValidationError):
            Preferences.model_validate_json(json.dumps(bad))
    memory = MemoryPreferences()
    assert memory.get("t", "u") == Preferences()
    memory.put("t", "u", Preferences(theme="dark"))
    assert memory.get("t", "u").theme == "dark"
    assert memory.get("t", "other") == Preferences()


def test_the_service_worker_never_keeps_an_api_answer_or_a_sign_in() -> None:
    worker = (PUBLIC / "workspace-sw.js").read_text()
    assert 'rest.startsWith("api/") || rest.startsWith("auth/")' in worker
    assert 'if (request.method !== "GET") return;' in worker
    assert "url.origin !== self.location.origin" in worker
    for banned in ("localStorage", "indexedDB", "postMessage", "importScripts", "eval("):
        assert banned not in worker, banned


def test_the_manifest_stays_inside_the_workspace() -> None:
    manifest = json.loads((PUBLIC / "workspace.webmanifest").read_text())
    assert (manifest["start_url"], manifest["scope"]) == ("./", "./")
    assert {i["src"] for i in manifest["icons"]} == {"icon-192.png", "icon-512.png"}
    for icon in ("workspace-icon-192.png", "workspace-icon-512.png"):
        assert (PUBLIC / icon).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_the_page_runs_only_its_own_code() -> None:
    policy = PAGE_HEADERS["Content-Security-Policy"]
    directives = dict(d.strip().split(" ", 1) for d in policy.split(";"))
    for name in ("default-src", "script-src", "style-src", "connect-src", "worker-src",
                 "manifest-src"):  # fmt: skip
        assert directives[name] == "'self'", name
    assert directives["frame-ancestors"] == "'none'"
    assert "camera=()" in PAGE_HEADERS["Permissions-Policy"]


def test_the_workspace_code_keeps_nothing_in_the_browser() -> None:
    sources = (REPO / "console" / "src" / "workspace").glob("*.ts*")
    for path in sources:
        code = re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.MULTILINE)  # not comments
        for banned in ("localStorage", "sessionStorage", "indexedDB", "dangerouslySetInnerHTML",
                       "innerHTML", "eval("):  # fmt: skip
            assert banned not in code, (path.name, banned)
        assert not re.search(r"style=\{", code), path.name  # the CSP allows no inline styles
