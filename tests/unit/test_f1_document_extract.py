"""F1 document reading in a confined step, on the real kernel (ADR-0033).

PDFs go through poppler's pdftotext, the only program the step may run, and only for a PDF;
DOCX and XLSX through the standard library, with DTDs and entities refused. No network.
"""

from __future__ import annotations

import base64
import platform
import shutil
from pathlib import Path
from typing import Any

import pytest
from tests.doctools import docx, docx_with, pdf, xlsx
from tests.pptxtools import deck

from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available

pytestmark = pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confined steps run on Linux aarch64 with Landlock ABI >= 6 only",
)
needs_poppler = pytest.mark.skipif(
    shutil.which("pdftotext") is None, reason="poppler's pdftotext is not installed"
)


def extract(work: Path, kind: str, data: bytes, max_chars: int = 10_000) -> dict[str, Any]:
    return run_confined(
        ["pel_core.sandbox.document_extract", "--format", kind],
        {"data_b64": base64.b64encode(data).decode(), "max_chars": max_chars},
        work_root=work, memory_mib=1024, cpu_seconds=60, max_tasks=16,
        cgroup=user_scopes_available(), timeout_seconds=90, should_cancel=lambda: False,
    )  # fmt: skip


@needs_poppler
def test_a_pdf_is_read_page_by_page(tmp_path: Path) -> None:
    result = extract(tmp_path, "pdf", pdf(["Quarterly travel policy", "Hotel limit 180 USD"]))
    assert (result["unit_kind"], result["units"]) == ("pages", 2)
    assert "Quarterly travel policy" in result["text"]
    assert "Hotel limit 180 USD" in result["text"]
    assert result["words"] >= 7
    assert result["truncated"] is False


@needs_poppler
def test_text_is_cut_at_the_limit(tmp_path: Path) -> None:
    found = extract(tmp_path, "pdf", pdf(["word " * 200]), max_chars=50)
    assert found["truncated"] is True
    assert len(found["text"]) == 50


def test_something_that_is_not_a_pdf_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SandboxFailed, match="not_a_pdf"):
        extract(tmp_path, "pdf", b"MZ not a pdf")


def test_a_word_document_gives_its_text_headings_and_tables(tmp_path: Path) -> None:
    data = docx([("Travel policy", "Heading1"), ("Hotels up to 180 USD.", None),
                 ("Meals", "Heading2"), ("Up to 60 USD a day.", None)], tables=2)  # fmt: skip
    result = extract(tmp_path, "docx", data)
    assert result["headings"] == ["Travel policy", "Meals"]
    assert result["tables"] == 2
    assert "Hotels up to 180 USD." in result["text"]


def test_a_workbook_gives_each_sheet(tmp_path: Path) -> None:
    data = xlsx({"Budget": [["Item", "Amount"], ["Hotel", "180"]], "Notes": [["Approved"]]})
    result = extract(tmp_path, "xlsx", data)
    assert (result["unit_kind"], result["units"]) == ("sheets", 2)
    assert result["headings"] == ["Budget", "Notes"]
    assert "Hotel\t180" in result["text"]
    assert "# Notes" in result["text"]


def test_a_deck_gives_its_slides(tmp_path: Path) -> None:
    result = extract(
        tmp_path, "pptx", deck([("Q3 review", "Revenue up", ""), ("Hiring plan", "Two roles", "")])
    )
    assert result["units"] == 2
    assert "Hiring plan" in result["text"]


@pytest.mark.parametrize(
    "document",
    [
        '<?xml version="1.0"?><!DOCTYPE w [<!ENTITY a "aaaa">]><w:document xmlns:w="x"/>',
        '<?xml version="1.0"?><!DOCTYPE w SYSTEM "file:///etc/passwd"><w:document/>',
    ],
)
def test_dtds_and_entities_are_refused_before_parsing(tmp_path: Path, document: str) -> None:
    with pytest.raises(SandboxFailed, match="xml_declarations"):
        extract(tmp_path, "docx", docx_with(document))


def test_a_zip_that_is_not_a_document_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SandboxFailed, match="not_a_workbook"):
        extract(tmp_path, "xlsx", docx([("x", None)]))
    with pytest.raises(SandboxFailed, match="unreadable"):
        extract(tmp_path, "docx", b"PK\x03\x04garbage")


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_the_step_runs_only_pdftotext_for_a_pdf_and_reaches_nothing(
    tmp_path: Path, kind: str
) -> None:
    home = tmp_path / "home"
    (home / ".config" / "mcp-pel").mkdir(parents=True)
    probe = run_confined(
        ["pel_core.sandbox.document_extract", "--format", kind, "--probe",
         "--probe-home", str(home)], {},
        work_root=tmp_path, memory_mib=1024, cpu_seconds=30, max_tasks=16,
        cgroup=user_scopes_available(), timeout_seconds=60, should_cancel=lambda: False,
    )  # fmt: skip
    if kind == "pdf" and shutil.which("pdftotext") is not None:
        assert probe["run_pdftotext"] == "allowed"
    else:
        assert probe["run_pdftotext"].startswith("blocked")
    for refused in ("run_other_program", "run_shell", "tcp", "read_operator_folder",
                    "read_passwd"):  # fmt: skip
        assert probe[refused].startswith("blocked"), (refused, probe)
