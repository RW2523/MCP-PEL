"""F1 multi-format ingestion over HTTP (ADR-0033): PDF, Word and Excel uploads are checked when
stored and read only in a confined step; analyze_document gives text up to L2 and counts only
above; a scan is transcribed by the (fake) vision model and says so; generate_embeddings embeds
the caller's own text; index_document takes the same formats. Real tokens, PostgreSQL, Qdrant."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.media import DOCX, JPEG, PDF, XLSX, sanitize_jpeg, sanitize_png
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.doctools import docx, pdf, xlsx
from tests.jpegtools import BASELINE, SECRET, exif, scanned_pdf, with_segments
from tests.pngtools import solid
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_documents import (  # noqa: F401 (fixtures)
    FakeOllama,
    finish,
    live_docs,
    ollama,
    vectors,
)
from tests.services.test_p5_vision import LOCK as VISION_LOCK
from tests.services.test_p8_console import server  # noqa: F401 (fixture)

pytestmark = pytest.mark.services


@pytest.fixture
def live_scan(
    real_settings: Settings,
    ollama: FakeOllama,  # noqa: F811
    vectors: QdrantStore,  # noqa: F811
) -> Iterator[LiveReal]:
    """The documents gateway, with a vision-capable model in its lock (a scan needs one)."""
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=VISION_LOCK, transport=httpx2.MockTransport(ollama), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    gateway = build_real_gateway(real_settings, adapters={"ollama": adapter}, vectors=vectors)
    yield from serve(gateway, real_settings)


def store(live: LiveReal, token: str, media_type: str, data: bytes, label: str = "L2") -> Any:
    return live.call(token, "store_artifact", {
        "media_type": media_type, "content_base64": base64.b64encode(data).decode(),
        "label": label,
    })  # fmt: skip


def stored(live: LiveReal, token: str, media_type: str, data: bytes, label: str = "L2") -> str:
    result = store(live, token, media_type, data, label)
    assert not result.get("isError"), result
    return str(result["structuredContent"]["artifact_id"])


def analyze(live: LiveReal, token: str, artifact_id: str) -> dict[str, Any]:
    body = live.call(token, "analyze_document", {"artifact_id": artifact_id})
    assert not body.get("isError"), body
    return finish(live, token, body["structuredContent"])


def test_pdf_word_and_excel_are_read_with_their_structure(
    live_docs: LiveReal,  # noqa: F811
    tokens: Tokens,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    report = analyze(live_docs, token, stored(live_docs, token, PDF,
                                              pdf(["Travel policy", "Hotel limit 180"])))  # fmt: skip
    assert report["state"] == "succeeded", report
    found = report["result"]
    assert (found["format"], found["unit_kind"], found["units"]) == ("pdf", "pages", 2)
    assert "Hotel limit 180" in found["text"]
    assert found["model_read"] is False
    word = analyze(
        live_docs,
        token,
        stored(
            live_docs,
            token,
            DOCX,
            docx([("Expenses", "Heading1"), ("Meals up to 45 euros.", None)], tables=1),
        ),
    )["result"]
    assert (word["headings"], word["tables"]) == (["Expenses"], 1)
    sheet = analyze(
        live_docs,
        token,
        stored(live_docs, token, XLSX, xlsx({"Budget": [["Item", "Amount"], ["Hotel", "180"]]})),
    )["result"]
    assert sheet["headings"] == ["Budget"]
    assert "Hotel\t180" in sheet["text"]


def test_an_l3_file_gives_counts_only(live_docs: LiveReal, tokens: Tokens) -> None:  # noqa: F811
    token = tokens.password("pel-test-runner", "analyst-a")
    data = docx([("Confidential plan", "Heading1"), ("Secret details here.", None)])
    found = analyze(live_docs, token, stored(live_docs, token, DOCX, data, label="L3"))["result"]
    assert (found["text"], found["headings"], found["label"]) == (None, [], "L3")
    assert found["words"] >= 4
    assert "Secret" not in json.dumps(found)


def test_a_plain_text_file_is_read_and_an_l3_one_gives_counts_only(
    live_docs: LiveReal,  # noqa: F811
    tokens: Tokens,
) -> None:
    """ADR-0060: a text file attached in the chat could not be read at all."""
    token = tokens.password("pel-test-runner", "analyst-a")
    data = b"Synthetic boat rules.\n\nThe harbour closes at 21:00."
    done = analyze(live_docs, token, stored(live_docs, token, "text/plain", data))["result"]
    assert (done["format"], done["unit_kind"], done["units"]) == ("text", "sections", 2)
    assert done["text"] == data.decode()
    assert done["model_read"] is False
    secret = stored(live_docs, token, "text/plain", data, label="L3")
    l3 = analyze(live_docs, token, secret)["result"]
    assert (l3["text"], l3["words"], l3["label"]) == (None, 8, "L3")
    assert "harbour" not in json.dumps(l3)


def test_bad_files_are_refused_when_stored(live_docs: LiveReal, tokens: Tokens) -> None:  # noqa: F811
    token = tokens.password("pel-test-runner", "analyst-a")
    for media_type, data in (
        (PDF, b"%PDF-1.4 no end marker"),
        (PDF, pdf(["x"]).replace(b"/Root", b"/Encrypt 9 0 R /Root")),
        (DOCX, xlsx({"S": [["a"]]})),  # a workbook claiming to be a Word file
        (XLSX, b"PK\x03\x04 not a zip"),
    ):
        assert store(live_docs, token, media_type, data).get("isError") is True, media_type


def test_a_scan_is_read_by_the_model_and_says_so(
    live_scan: LiveReal,
    tokens: Tokens,
    ollama: FakeOllama,  # noqa: F811
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    ollama.answer = "Receipt: taxi 32 euros"
    body = analyze(
        live_scan, token, stored(live_scan, token, "image/png", solid(32, 32, (240, 240, 240)))
    )
    assert body["state"] == "succeeded", body
    found = body["result"]
    assert (found["format"], found["model_read"], found["text"]) == (
        "scan", True, "Receipt: taxi 32 euros",
    )  # fmt: skip
    l3 = analyze(
        live_scan,
        token,
        stored(live_scan, token, "image/png", solid(32, 32, (240, 240, 240)), label="L3"),
    )
    assert (l3["state"], l3.get("error_code")) == ("failed", "label_not_readable")


def _watch(model: FakeOllama, monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The pictures the (fake) vision model is shown, in order."""
    shown: list[bytes] = []
    answer = FakeOllama.__call__

    def look(self: FakeOllama, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/chat":
            for message in json.loads(request.content)["messages"]:
                shown.extend(base64.b64decode(i) for i in message.get("images", ()))
        return answer(self, request)

    monkeypatch.setattr(FakeOllama, "__call__", look)
    return shown


def test_a_photo_of_a_page_is_read_from_a_picture_made_here(
    live_scan: LiveReal,
    tokens: Tokens,
    ollama: FakeOllama,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown = _watch(ollama, monkeypatch)
    token = tokens.password("pel-test-runner", "analyst-a")
    ollama.answer = "INVOICE 42"
    photo = with_segments(BASELINE, exif(6))
    found = analyze(live_scan, token, stored(live_scan, token, JPEG, photo))["result"]
    assert (found["format"], found["text"], found["model_read"]) == ("scan", "INVOICE 42", True)
    assert (found["model_read_pages"], found["unread_pages"]) == (1, 0)
    _, info = sanitize_png(shown[0])  # a clean PNG, turned upright; never the JPEG itself
    assert (info.width, len(shown)) == (1600, 1)
    l3 = analyze(live_scan, token, stored(live_scan, token, JPEG, photo, label="L3"))
    assert (l3["state"], l3.get("error_code"), len(shown)) == ("failed", "label_not_readable", 1)
    assert store(live_scan, token, JPEG, BASELINE[:200]).get("isError") is True


def test_a_stored_photo_has_lost_its_place_and_device(live_scan: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    photo = with_segments(BASELINE, exif(6))
    result = store(live_scan, token, JPEG, photo)["structuredContent"]
    clean, _ = sanitize_jpeg(photo)
    assert SECRET in photo
    assert SECRET not in clean
    assert result["size_bytes"] == len(clean)


def test_the_scanned_pages_of_a_pdf_are_read_and_the_rest_is_kept(
    live_scan: LiveReal,
    tokens: Tokens,
    ollama: FakeOllama,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown = _watch(ollama, monkeypatch)
    token = tokens.password("pel-test-runner", "analyst-a")
    ollama.answer = "Scanned words"
    mixed = stored(
        live_scan, token, PDF, scanned_pdf(["Typed first", BASELINE, None, "Typed last"])
    )
    found = analyze(live_scan, token, mixed)["result"]
    assert (found["format"], found["units"]) == ("pdf", 4)
    assert found["text"] == "Typed first\n\nScanned words\n\nTyped last"
    assert (found["model_read"], found["model_read_pages"], found["unread_pages"]) == (True, 1, 0)
    assert (found["words"], found["truncated"]) == (6, False)
    assert len(shown) == 1  # the blank page was not shown
    # The same file above L2: counts only, and no page is shown to a model.
    secret = stored(live_scan, token, PDF, scanned_pdf(["Typed", BASELINE]), label="L3")
    l3 = analyze(live_scan, token, secret)["result"]
    assert (l3["text"], l3["model_read"], l3["unread_pages"], len(shown)) == (None, False, 1, 1)


def test_a_long_scan_stops_at_ten_pages_and_says_what_is_missing(
    live_scan: LiveReal,
    tokens: Tokens,
    ollama: FakeOllama,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown = _watch(ollama, monkeypatch)
    token = tokens.password("pel-test-runner", "analyst-a")
    ollama.answer = "Page"
    long = stored(live_scan, token, PDF, scanned_pdf([BASELINE] * 12))
    found = analyze(live_scan, token, long)["result"]
    assert (found["model_read_pages"], found["unread_pages"], found["truncated"]) == (10, 2, True)
    assert len(shown) == 10
    ollama.answer = ":["  # what the real model answered when made to use JSON
    unusable = analyze(live_scan, token, stored(live_scan, token, PDF, scanned_pdf([BASELINE])))
    assert (unusable["state"], unusable["error_code"]) == ("failed", "unusable_model_output")
    partly = stored(live_scan, token, PDF, scanned_pdf(["Typed", BASELINE]))
    found = analyze(live_scan, token, partly)["result"]
    assert (found["text"], found["model_read"], found["unread_pages"]) == ("Typed", False, 1)


def test_another_persons_file_cannot_be_analyzed(live_docs: LiveReal, tokens: Tokens) -> None:  # noqa: F811
    owner = tokens.password("pel-test-runner", "analyst-a")
    artifact = stored(live_docs, owner, PDF, pdf(["Mine"]))
    other = tokens.password("pel-test-runner", "employee-a")
    theirs = live_docs.call(other, "analyze_document", {"artifact_id": artifact})
    missing = live_docs.call(other, "analyze_document", {"artifact_id": "art-" + "0" * 32})
    assert theirs.get("isError") is True
    assert theirs["content"] == missing["content"]


def test_embeddings_of_ones_own_text(
    live_docs: LiveReal,  # noqa: F811
    tokens: Tokens,
    ollama: FakeOllama,  # noqa: F811
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    body = live_docs.call(token, "generate_embeddings",
                          {"texts": ["hotel limit", "meal allowance"], "purpose": "query"})  # fmt: skip
    assert not body.get("isError"), body
    result = finish(live_docs, token, body["structuredContent"])["result"]
    assert result["dimensions"] == 768
    assert len(result["vectors"]) == 2
    assert all(len(v) == 768 for v in result["vectors"])
    assert "search_query: hotel limit" in ollama.embedded
    too_many = live_docs.call(token, "generate_embeddings", {"texts": ["x"] * 17})
    assert too_many.get("isError") is True


def test_a_pdf_can_be_indexed_and_searched(live_docs: LiveReal, tokens: Tokens) -> None:  # noqa: F811
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = stored(live_docs, token, PDF, pdf(["Travel policy. The hotel limit is 180 euros."]))
    body = live_docs.call(token, "index_document", {"artifact_id": artifact})
    indexed = finish(live_docs, token, body["structuredContent"])
    assert indexed["state"] == "succeeded", indexed
    assert indexed["result"]["chunks"] >= 1


def test_indexing_records_lineage_and_the_console_shows_it(
    live_docs: LiveReal,  # noqa: F811
    tokens: Tokens,
    server: Any,  # noqa: F811
    identities: dict[str, Any],
) -> None:
    from tests.services.test_p8_console import Browser

    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = stored(live_docs, token, PDF, pdf(["Lineage test. The meal limit is 45 euros."]))
    body = live_docs.call(token, "index_document", {"artifact_id": artifact})
    indexed = finish(live_docs, token, body["structuredContent"])
    document = indexed["result"]["document_id"]
    operator = Browser(server, identities, "operator-a")
    view = operator.http.get(f"/api/v1/lineage/{artifact}").json()
    pairs = {(e["direction"], e["kind"], e["id"], e["label"]) for e in view["edges"]}
    assert ("input", "artifact", artifact, "L2") in pairs
    assert ("output", "document", document, "L2") in pairs
    assert {e["capability"] for e in view["edges"]} == {"index_document"}
    assert operator.http.get("/api/v1/lineage/not-a-handle").status_code == 400
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get(f"/api/v1/lineage/{artifact}").status_code == 403
