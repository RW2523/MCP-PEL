"""ADR-0049 on this DGX Spark: a phone photo of a page (JPEG, sideways) and a PDF with a scanned
page, read by the real Qwen4 vision model through the gateway, the confined drawing step and
MCP-PEL's own Ollama. Synthetic pages only. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.media import JPEG, PDF
from pel_core.settings import Settings
from tests.jpegtools import exif, scanned_pdf, with_segments
from tests.services.conftest import Tokens, serve
from tests.services.test_f1_documents_device import finish, store
from tests.services.test_p5_vision_device import running

pytestmark = pytest.mark.spark
RECEIPT = ("Invoice 4417", "Taxi 32.50 EUR", "Hotel 180.00 EUR", "Total 212.50 EUR")


def photo(work: Path, lines: tuple[str, ...], *, sideways: bool = False) -> bytes:
    """A page of typed lines as a JPEG picture, as a camera held sideways would save it."""
    page = scanned_pdf([") Tj 0 -28 Td (".join(lines)])  # one text line under the other
    if sideways:
        page = page.replace(b"/MediaBox", b"/Rotate 270 /MediaBox")
    source = work / "page.pdf"
    source.write_bytes(page)
    drawn = subprocess.run(  # noqa: S603 - a fixed program, our own test file
        ["/usr/bin/pdftoppm", "-q", "-jpeg", "-scale-to", "1400", "-singlefile", str(source)],
        capture_output=True, check=True,
    ).stdout  # fmt: skip
    return with_segments(drawn, exif(6)) if sideways else drawn


def test_a_photo_and_a_scanned_pdf_are_read_by_the_real_model(
    real_settings: Settings, tokens: Tokens, tmp_path: Path
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        started = time.monotonic()
        picture = store(live, token, JPEG, photo(tmp_path, RECEIPT, sideways=True))
        body = live.call(token, "analyze_document", {"artifact_id": picture})["structuredContent"]
        read = finish(live, token, body)
        print(f"\nphoto ({time.monotonic() - started:.0f} s incl. cold start): {read}")
        assert read["state"] == "succeeded", read
        assert read["result"]["model_read"] is True
        for line in RECEIPT:
            assert line.casefold() in read["result"]["text"].casefold()

        started = time.monotonic()
        note = photo(tmp_path, ("Meeting room 12", "Booked by Jonas Berg", "Until 16:45"))
        mixed = store(live, token, PDF, scanned_pdf(["Typed cover page", note, None]))
        body = live.call(token, "analyze_document", {"artifact_id": mixed})["structuredContent"]
        found = finish(live, token, body)
        print(f"pdf ({time.monotonic() - started:.0f} s): {found}")
        result = found["result"]
        assert (result["units"], result["model_read_pages"], result["unread_pages"]) == (3, 1, 0)
        assert result["text"].startswith("Typed cover page")
        for line in ("Meeting room 12", "Jonas Berg", "16:45"):
            assert line.casefold() in result["text"].casefold()
    finally:
        server.close()
    assert not running()
