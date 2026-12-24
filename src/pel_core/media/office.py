"""Word, Excel and PDF files entering the private boundary (F1, ADR-0033): checked, never parsed.

When one is stored only its outer structure is checked; the content is read only inside a
confined step (``pel_core.sandbox.document_extract``):

- DOCX and XLSX: the same zip checks as PowerPoint (entry count, sizes, compression ratio, safe
  names, no encryption), with the part each must hold;
- PDF: the ``%PDF-1.x`` header, an ``%%EOF`` marker near the end, and nothing encrypted (an
  ``/Encrypt`` dictionary is refused: such a file cannot be read without its password anyway).
"""

from __future__ import annotations

import re

from pel_core.media.png import MediaRefused
from pel_core.media.pptx import PPTX, check_ooxml

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PDF = "application/pdf"
DOCUMENT_FORMATS = {PDF: "pdf", DOCX: "docx", XLSX: "xlsx", PPTX: "pptx"}
"""Media types the confined reader understands, and its format names."""
_HEADER = re.compile(rb"^%PDF-1\.[0-7]")


def check_docx(data: bytes) -> None:
    check_ooxml(data, ("[Content_Types].xml", "word/document.xml"), "not a Word document")


def check_xlsx(data: bytes) -> None:
    check_ooxml(data, ("[Content_Types].xml", "xl/workbook.xml"), "not a workbook")


def check_pdf(data: bytes) -> None:
    if not _HEADER.match(data[:16]):
        raise MediaRefused("not a pdf")
    if b"%%EOF" not in data[-2048:]:
        raise MediaRefused("truncated pdf")
    if b"/Encrypt" in data:
        raise MediaRefused("encrypted pdf")


def check_document(media_type: str, data: bytes) -> None:
    """Raise MediaRefused unless ``data`` is a well-formed file of ``media_type``."""
    {PDF: check_pdf, DOCX: check_docx, XLSX: check_xlsx}[media_type](data)
