"""Remediation of 2026-12-31: a long document in a non-Latin script could not be read at all.

The confined step's answer was JSON with every such character written as six ASCII bytes, and the
gateway accepts 256 KiB. A document within the reviewed limit of 200,000 characters was then
refused as ``extract_output_too_large``. Fails on the code at bd6dcab.
"""

from __future__ import annotations

import platform

import pytest
from tests.doctools import docx

from pel_core.jobs.analysis import extract_document
from pel_core.jobs.documents import INDEX_MAX_CHARS
from pel_core.media import DOCX
from pel_core.sandbox.confine import landlock_abi


@pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confined steps run on Linux aarch64 with Landlock ABI >= 6 only",
)
def test_a_long_document_in_a_non_latin_script_is_read() -> None:
    paragraph = "Ĝis la revido, δοκιμή, 会議の議事録、出張の規則。" * 40
    count = INDEX_MAX_CHARS // len(paragraph) + 2
    found = extract_document(
        DOCX,
        docx([(paragraph, None)] * count),
        max_chars=INDEX_MAX_CHARS,
        should_cancel=lambda: False,
    )
    assert found["truncated"] is True
    assert len(str(found["text"])) > INDEX_MAX_CHARS * 0.95
    assert "会議の議事録" in str(found["text"])
