"""PDF, Word and Excel files in the managed viewer, through the real gateway, store and sign-in:
shown as text to their owner, saved only as a download, unknown to everyone else."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.gateway.app import build_real_gateway
from pel_core.media import DOCX, PDF, XLSX
from pel_core.settings import Settings
from tests.doctools import docx, pdf, xlsx
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count
from tests.services.test_p8_viewer import Person, store

pytestmark = pytest.mark.services

FILES = [
    (PDF, "pdf", pdf(["Travel policy", "Hotel limit 180 USD"]), "--- Page 2 ---\nHotel limit"),
    (DOCX, "docx", docx([("Travel policy", "Heading1"), ("Hotel limit", None)]), "Hotel limit"),
    (XLSX, "xlsx", xlsx({"Budget": [["Hotel limit", "180"]]}), "# Budget\nHotel limit\t180"),
]


@pytest.fixture
def live_viewer(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_viewer": True})
    yield from serve(build_real_gateway(settings), real_settings)


@pytest.mark.parametrize(("media_type", "ending", "data", "expected"), FILES)
def test_a_document_is_shown_as_text_to_its_owner_only(
    live_viewer: LiveReal, tokens: Tokens, identities: dict[str, Any], app_engine: Engine,
    media_type: str, ending: str, data: bytes, expected: str,
) -> None:  # fmt: skip
    artifact = store(live_viewer, tokens.password("pel-test-runner", "analyst-a"), data, media_type)
    owner = Person(live_viewer, identities, "analyst-a")
    path = f"/api/artifacts/{artifact}/content"
    before = audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed")
    shown = owner.get(path)
    assert shown.status_code == 200, shown.text
    assert shown.headers["content-type"] == "text/plain; charset=utf-8"
    assert expected in shown.text
    saved = owner.get(f"{path}?download=1")
    assert saved.content == data
    assert saved.headers["content-type"] == media_type
    assert saved.headers["content-disposition"] == f'attachment; filename="{artifact}.{ending}"'
    assert audit_count(app_engine, "user-analyst-a", "view_artifact", "allowed") == before + 2
    colleague = Person(live_viewer, identities, "employee-a")
    assert colleague.get(path).status_code == 404
    assert colleague.get(f"{path}?download=1").status_code == 404
