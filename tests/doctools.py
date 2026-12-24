"""Tiny synthetic PDF, DOCX and XLSX files for tests (F1). No real documents."""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape


def pdf(pages: list[str]) -> bytes:
    """A minimal, valid PDF: one line of Helvetica text per page."""
    objects: list[bytes] = []
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(len(pages)))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode())
    font = 3 + 2 * len(pages)
    for index, line in enumerate(pages):
        content = 4 + 2 * index
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        )
        text = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET".encode()
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
              .encode())  # fmt: skip
    return out.getvalue()


_CT = '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>'  # noqa: E501
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _zip(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", _CT)
        for name, body in parts.items():
            archive.writestr(name, body)
    return out.getvalue()


def docx(paragraphs: list[tuple[str, str | None]], tables: int = 0) -> bytes:
    """Paragraphs as (text, style); a style such as "Heading1" makes a heading."""
    body = ""
    for text, style in paragraphs:
        props = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
        body += f"<w:p>{props}<w:r><w:t>{escape(text)}</w:t></w:r></w:p>"
    body += (
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl>" * tables
    )
    document = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{_W}"><w:body>{body}</w:body></w:document>'  # noqa: E501
    return _zip({"word/document.xml": document})


def docx_with(document_xml: str) -> bytes:
    return _zip({"word/document.xml": document_xml})


def xlsx(sheets: dict[str, list[list[str]]]) -> bytes:
    shared: list[str] = []
    parts: dict[str, str] = {}
    entries = ""
    for index, (title, rows) in enumerate(sheets.items(), start=1):
        entries += f'<sheet name="{escape(title)}" sheetId="{index}"/>'
        xml_rows = ""
        for r, row in enumerate(rows, start=1):
            cells = ""
            for value in row:
                if value.replace(".", "", 1).isdigit():
                    cells += f"<c><v>{value}</v></c>"
                else:
                    shared.append(value)
                    cells += f'<c t="s"><v>{len(shared) - 1}</v></c>'
            xml_rows += f'<row r="{r}">{cells}</row>'
        parts[f"xl/worksheets/sheet{index}.xml"] = (
            f'<?xml version="1.0"?><worksheet xmlns="{_S}"><sheetData>{xml_rows}</sheetData></worksheet>'  # noqa: E501
        )
    parts["xl/workbook.xml"] = (
        f'<?xml version="1.0"?><workbook xmlns="{_S}"><sheets>{entries}</sheets></workbook>'
    )
    items = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
    parts["xl/sharedStrings.xml"] = f'<?xml version="1.0"?><sst xmlns="{_S}">{items}</sst>'
    return _zip(parts)
