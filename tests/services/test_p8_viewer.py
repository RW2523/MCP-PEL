"""P8 managed viewer against the real stack: a person sees their own artifacts' raw content in a
browser session (pel-viewer audience, managed_viewer recipient), and nobody else does. Artifacts
are stored through the real MCP gateway; viewer sessions come from the ``pel-viewer-test``
client's password-grant tokens (the browser sign-in is tested in tests/browser)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.gateway.app import build_real_gateway
from pel_core.media import sanitize_jpeg
from pel_core.settings import Settings
from tests.jpegtools import BASELINE, SECRET, exif, with_segments
from tests.pngtools import solid
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count, tokens_for

pytestmark = pytest.mark.services


@pytest.fixture
def live_viewer(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_viewer": True})
    yield from serve(build_real_gateway(settings), real_settings)


def store(live: LiveReal, token: str, data: bytes, media_type: str = "image/png") -> str:
    out = live.call(token, "store_artifact", {
        "media_type": media_type, "content_base64": base64.b64encode(data).decode()})  # fmt: skip
    assert out.get("isError") is not True, out
    return str(out["structuredContent"]["artifact_id"])


class Person:
    """A browser session in the viewer for one synthetic person."""

    def __init__(self, live: LiveReal, identities: dict[str, Any], user: str,
                 client: str = "pel-viewer-test") -> None:  # fmt: skip
        assert live.gateway.viewer is not None
        self.session = live.gateway.viewer.sessions.open_session(
            tokens_for(identities, user, client)
        )
        self.base = live.url.rsplit("/mcp", 1)[0] + "/viewer"
        self.cookie = f"pel_viewer_session={self.session.id}" if self.session else ""

    def get(self, path: str) -> httpx2.Response:
        with httpx2.Client(timeout=10, follow_redirects=False) as http:
            return http.get(self.base + path, headers={"Cookie": self.cookie})


def test_the_viewer_is_off_unless_switched_on(live_real: LiveReal) -> None:
    base = live_real.url.rsplit("/mcp", 1)[0]
    assert httpx2.get(f"{base}/viewer/api/session").status_code == 404


def test_a_person_sees_their_own_image_and_the_read_is_audited(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any], app_engine: Engine
) -> None:
    image = solid(8, 8, (200, 30, 30))
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"), image)
    analyst = Person(live_viewer, identities, "analyst-a")
    listed = analyst.get("/api/artifacts").json()["artifacts"]
    assert artifact in {a["artifact_id"] for a in listed}
    assert all("content" not in a and "storage_name" not in a for a in listed)
    before = audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed")
    shown = analyst.get(f"/api/artifacts/{artifact}/content")
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert shown.headers["cache-control"] == "no-store"
    assert shown.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed") == before + 1


def test_a_photo_is_shown_without_its_metadata(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    """ADR-0049: what the viewer serves is the rebuilt file."""
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = store(live_viewer, token, with_segments(BASELINE, exif(6)), "image/jpeg")
    analyst = Person(live_viewer, identities, "analyst-a")
    shown = analyst.get(f"/api/artifacts/{artifact}/content")
    assert shown.headers["content-type"] == "image/jpeg"
    assert shown.content == sanitize_jpeg(with_segments(BASELINE, exif(6)))[0]
    assert SECRET not in shown.content
    saved = analyst.get(f"/api/artifacts/{artifact}/content?download=1")
    assert ".jpg" in saved.headers["content-disposition"]


def test_nobody_else_sees_it(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any], app_engine: Engine
) -> None:
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"),
                     solid(4, 4, (0, 0, 255)))  # fmt: skip
    colleague = Person(live_viewer, identities, "employee-a")  # same tenant, another person
    before = audit_count(app_engine, "user-employee-a", "view_artifact", "denied")
    theirs = colleague.get(f"/api/artifacts/{artifact}/content")
    nobodys = colleague.get("/api/artifacts/art-" + "0" * 32 + "/content")
    assert theirs.status_code == nobodys.status_code == 404
    assert theirs.json() == nobodys.json()
    assert artifact not in {
        a["artifact_id"] for a in colleague.get("/api/artifacts").json()["artifacts"]
    }
    assert audit_count(app_engine, "user-employee-a", "view_artifact", "denied") == before + 2
    other_tenant = Person(live_viewer, identities, "analyst-b")
    assert other_tenant.session is None  # analyst-b's registry client is another tenant's


def test_an_operator_has_no_viewer_access(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"),
                     solid(2, 2, (1, 2, 3)))  # fmt: skip
    operator = Person(live_viewer, identities, "operator-a")
    assert operator.get("/api/artifacts").status_code == 403
    assert operator.get(f"/api/artifacts/{artifact}/content").status_code == 403


def test_an_mcp_host_never_gets_raw_content(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = store(live_viewer, token, solid(2, 2, (9, 9, 9)))
    base = live_viewer.url.rsplit("/mcp", 1)[0]
    bearer = httpx2.get(f"{base}/viewer/api/artifacts/{artifact}/content",
                        headers={"Authorization": f"Bearer {token}"})  # fmt: skip
    assert bearer.status_code == 401  # a gateway token is no viewer session
    assert live_viewer.gateway.viewer is not None
    sessions = live_viewer.gateway.viewer.sessions
    assert sessions.open_session(tokens_for(identities, "analyst-a", "pel-test-runner")) is None
    assert sessions.open_session(tokens_for(identities, "operator-a", "pel-console-test")) is None
    listed = live_viewer.call(token, "list_artifacts", {})["structuredContent"]
    assert "content_base64" not in json.dumps(listed)


def test_text_is_shown_as_text_never_run(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    hostile = b"<script>alert(document.cookie)</script><img src=x onerror=alert(1)>"
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"), hostile,
                     "text/plain")  # fmt: skip
    shown = Person(live_viewer, identities, "analyst-a").get(f"/api/artifacts/{artifact}/content")
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "text/plain; charset=utf-8"
    assert "sandbox" in shown.headers["content-security-policy"]
    assert shown.content == hostile  # byte for byte, as text


def test_a_deleted_artifact_is_gone_from_the_viewer(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = store(live_viewer, token, solid(3, 3, (5, 5, 5)))
    analyst = Person(live_viewer, identities, "analyst-a")
    assert analyst.get(f"/api/artifacts/{artifact}/content").status_code == 200
    live_viewer.call(token, "delete_artifact", {"artifact_id": artifact})
    assert analyst.get(f"/api/artifacts/{artifact}/content").status_code == 404


def test_an_altered_file_is_never_shown(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any], migrator: Engine,
    real_settings: Settings,
) -> None:  # fmt: skip
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"),
                     solid(3, 3, (7, 7, 7)))  # fmt: skip
    with migrator.connect() as db:
        name = db.execute(text("SELECT storage_name FROM pel.artifacts WHERE id = :i"),
                          {"i": artifact}).scalar_one()  # fmt: skip
    path = real_settings.artifact_dir / name
    original = path.read_bytes()
    path.write_bytes(original[:-1] + b"\x00")
    try:
        shown = Person(live_viewer, identities, "analyst-a").get(
            f"/api/artifacts/{artifact}/content"
        )
        assert shown.status_code == 404
    finally:
        path.write_bytes(original)  # leave the shared store consistent for backups and drills


def test_a_presentation_is_shown_as_its_slide_text(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any]
) -> None:
    """Remediation: a stored .pptx was listed in the viewer but opening it returned 404. The
    deck is read by the same confined parser as extract_presentation and shown as plain text;
    the file itself never leaves, and nothing goes over MCP."""
    from pel_core.media.pptx import PPTX
    from tests.pptxtools import deck

    data = deck([("Quarterly plan", "Hire two engineers", "Speak slowly"),
                 ("&lt;script&gt;x&lt;/script&gt;", "Budget review", "")])  # fmt: skip
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"), data, PPTX)
    shown = Person(live_viewer, identities, "analyst-a").get(f"/api/artifacts/{artifact}/content")
    assert shown.status_code == 200, shown.text
    assert shown.headers["content-type"] == "text/plain; charset=utf-8"
    assert "sandbox" in shown.headers["content-security-policy"]
    body = shown.text
    assert "Quarterly plan" in body
    assert "Hire two engineers" in body
    assert "Notes: Speak slowly" in body
    assert "<script>x</script>" in body  # shown as text, never run
    assert not shown.content.startswith(b"PK")  # never the file itself
