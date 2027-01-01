"""ADR-0061: a person's own picture inside the workspace page, against the real stack: Cedar, the
owner check, the label and the audit log decide, as in the managed viewer."""

from __future__ import annotations

import base64
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine

from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.pngtools import solid
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.services
ACTION = "workspace_preview"


@pytest.fixture
def live(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_workspace": True})
    yield from serve(build_real_gateway(settings), real_settings)


def keep(live: LiveReal, token: str, data: bytes, media: str = "image/png",
         label: str = "L2") -> str:  # fmt: skip
    out = live.call(token, "store_artifact", {
        "media_type": media, "content_base64": base64.b64encode(data).decode(), "label": label,
    })  # fmt: skip
    assert out.get("isError") is not True, out
    return str(out["structuredContent"]["artifact_id"])


def test_a_person_sees_their_own_picture_in_the_page_and_it_is_audited(
    live: LiveReal,
    tokens: Tokens,
    identities: dict[str, Any],
    app_engine: Engine,
) -> None:
    picture = keep(live, tokens.password("pel-test-runner", "employee-a"), solid(8, 8, (9, 9, 9)))
    me = Person(live, identities, "employee-a")
    before = audit_count(app_engine, "user-employee-a", ACTION, "allowed")
    shown = me.get(f"/api/v1/previews/{picture}")
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["cache-control"] == "no-store"
    assert shown.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert shown.headers["cross-origin-resource-policy"] == "same-origin"
    assert shown.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert audit_count(app_engine, "user-employee-a", ACTION, "allowed") == before + 1
    gone = live.call(tokens.password("pel-test-runner", "employee-a"), "delete_artifact",
                     {"artifact_id": picture})  # fmt: skip
    assert gone.get("isError") is not True
    assert me.get(f"/api/v1/previews/{picture}").status_code == 404


def test_someone_elses_an_l3_or_another_kind_of_file_looks_like_none(
    live: LiveReal,
    tokens: Tokens,
    identities: dict[str, Any],
    app_engine: Engine,
) -> None:
    mine = tokens.password("pel-test-runner", "employee-a")
    theirs = keep(live, tokens.password("pel-test-runner", "analyst-a"), solid(4, 4, (0, 0, 255)))
    secret = keep(live, mine, solid(5, 5, (1, 2, 3)), label="L3")
    text = keep(live, mine, b"Synthetic words.", media="text/plain")
    me = Person(live, identities, "employee-a")
    before = audit_count(app_engine, "user-employee-a", ACTION, "denied")
    answers = [me.get(f"/api/v1/previews/{i}") for i in (theirs, secret, text, "art-" + "0" * 32)]
    assert [a.status_code for a in answers] == [404] * 4
    assert len({a.text for a in answers}) == 1
    assert audit_count(app_engine, "user-employee-a", ACTION, "denied") == before + 4


def test_without_a_session_or_over_mcp_there_is_no_preview(
    live: LiveReal,
    tokens: Tokens,
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    picture = keep(live, token, solid(6, 6, (7, 7, 7)))
    base = live.url.rsplit("/mcp", 1)[0]
    for headers in ({}, {"Authorization": f"Bearer {token}"}):
        answer = httpx2.get(f"{base}/workspace/api/v1/previews/{picture}", headers=headers)
        assert answer.status_code == 401
    assert live.call(token, ACTION, {"artifact_id": picture}).get("isError") is True
