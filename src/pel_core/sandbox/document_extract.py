"""Reading documents inside a confined step (F1, ADR-0033): ``python -I -m
pel_core.sandbox.document_extract``.

Started by ``run_confined`` with an empty environment and a fresh work folder. It confines itself
(Landlock, seccomp, rlimits; no network at all) before it reads the document from stdin, then:

- **PDF**: writes the file into its work folder and runs ``/usr/bin/pdftotext`` (poppler, the DGX
  OS package; owner decision 2026-12-24) on it. That one program and its loader are the only
  files this process may execute, and only for a PDF; it inherits the same confinement.
- **PDF page, JPEG** (ADR-0049): draws one page, or a photo of one, as a PNG with
  ``/usr/bin/pdftoppm`` (the same package), so that the vision model gets a picture made here and
  never the file itself. For these two it is the only program that may run.
- **DOCX, XLSX, PPTX**: the standard library's zip and XML readers. A part that declares a DTD or
  an entity is refused before it is parsed (no entity expansion, no external references).

It writes one JSON object back: the structure (pages, sheets, slides, headings, tables, words)
and the text, cut at ``max_chars``. It never sees a person, a grant or a database.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import posixpath
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pel_core
from pel_core.media.jpeg import JpegInfo, sanitize_jpeg
from pel_core.media.png import MediaRefused
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 48 * 1024 * 1024
PDFTOTEXT = Path("/usr/bin/pdftotext")
LOADER = Path("/usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1")
PDFTOPPM = Path("/usr/bin/pdftoppm")
FORMATS = ("pdf", "docx", "xlsx", "pptx", "pdf-page", "jpeg")
PROGRAMS = {"pdf": PDFTOTEXT, "pdf-page": PDFTOPPM, "jpeg": PDFTOPPM}
"""The one program each format may run; the others may run none."""
PICTURE_PIXELS = 1600
"""The longer side of a drawn page: about 140 dpi for A4, and small enough for one request."""
BLANK_PIXELS, BLANK_CONTRAST = 400, 12
MAX_PAGES = 5000
MAX_PART_BYTES = 32 * 1024 * 1024
PDF_SECONDS = 60
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


class Refused(Exception):
    """The document cannot be read safely; the code says why (never its content)."""


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


def _xml(archive: zipfile.ZipFile, name: str) -> ElementTree.Element:
    info = archive.getinfo(name)
    if info.file_size > MAX_PART_BYTES:
        raise Refused("part_too_large")
    raw = archive.read(info)
    head = raw[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in raw.upper():
        raise Refused("xml_declarations")
    try:
        return ElementTree.fromstring(raw)  # noqa: S314 - no DTD or entity (checked above)
    except ElementTree.ParseError:
        raise Refused("bad_xml") from None


def _related(archive: zipfile.ZipFile, part: str, kind: str) -> dict[str, str] | None:
    """The parts of one kind that ``part`` names in its relations, by relation id; None when the
    file has no relations for it. Only entries of this archive under the same top folder count."""
    names = set(archive.namelist())
    folder, base = posixpath.split(part)
    relations = f"{folder}/_rels/{base}.rels"
    if relations not in names:
        return None
    found = {}
    for relation in _xml(archive, relations).iter(f"{_PR}Relationship"):
        target = relation.get("Target", "")
        whole = target.lstrip("/") if target.startswith("/") else f"{folder}/{target}"
        path, given = posixpath.normpath(whole), relation.get("Id")
        if (
            given
            and relation.get("Type", "").rsplit("/", 1)[-1] == kind
            and relation.get("TargetMode", "Internal") == "Internal"
            and path.startswith(f"{folder}/")
            and path in names
        ):
            found[given] = path
    return found


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _docx(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if "word/document.xml" not in archive.namelist():
            raise Refused("not_a_document")
        root = _xml(archive, "word/document.xml")
    paragraphs, headings = [], []
    for paragraph in root.iter(f"{_W}p"):
        text = "".join(t.text or "" for t in paragraph.iter(f"{_W}t")).strip()
        if not text:
            continue
        paragraphs.append(text)
        style = paragraph.find(f"{_W}pPr/{_W}pStyle")
        if style is not None and str(style.get(f"{_W}val", "")).lower().startswith("heading"):
            headings.append(text[:120])
    tables = sum(1 for _ in root.iter(f"{_W}tbl"))
    return {"unit_kind": "sections", "units": max(1, len(headings)), "headings": headings[:20],
            "tables": tables, "text": "\n".join(paragraphs)}  # fmt: skip


def _xlsx(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        if "xl/workbook.xml" not in names:
            raise Refused("not_a_workbook")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for item in _xml(archive, "xl/sharedStrings.xml").iter(f"{_S}si"):
                shared.append("".join(t.text or "" for t in item.iter(f"{_S}t")))
        workbook = _xml(archive, "xl/workbook.xml")
        parts = _related(archive, "xl/workbook.xml", "worksheet")
        titles, read = [], set()
        lines: list[str] = []
        for sheet in workbook.iter(f"{_S}sheet"):
            title = str(sheet.get("name", ""))[:80]
            if parts is not None:
                name = parts.get(sheet.get(f"{_R}id", ""))
            else:  # a bare file without relations: only the numbers can match
                name = f"xl/worksheets/sheet{sheet.get('sheetId', '')}.xml"
            if name not in names or name in read:  # a chart sheet, or a part that is not there
                lines.append(f"# {title} (not read)")
                continue
            titles.append(title)
            read.add(name)
            lines.append(f"# {title}")
            for row in _xml(archive, name).iter(f"{_S}row"):
                cells = []
                for cell in row.iter(f"{_S}c"):
                    value = cell.find(f"{_S}v")
                    inline = cell.find(f"{_S}is")
                    if cell.get("t") == "s" and value is not None and (value.text or "").isdigit():
                        position = int(value.text or "0")
                        cells.append(shared[position] if position < len(shared) else "")
                    elif inline is not None:
                        cells.append("".join(t.text or "" for t in inline.iter(f"{_S}t")))
                    elif value is not None:
                        cells.append(value.text or "")
                if any(c.strip() for c in cells):
                    lines.append("\t".join(cells))
        if not lines:
            raise Refused("not_a_workbook")
    return {"unit_kind": "sheets", "units": len(titles), "headings": titles[:20],
            "tables": len(titles), "text": "\n".join(lines)}  # fmt: skip


def _slides(archive: zipfile.ZipFile) -> list[str]:
    """The slides the deck shows, in its order; by file number when it names none."""
    parts = _related(archive, "ppt/presentation.xml", "slide")
    if parts is None or "ppt/presentation.xml" not in archive.namelist():
        files = (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d{1,4}\.xml", n))
        return sorted(files, key=lambda n: int(re.findall(r"\d+", n)[-1]))
    shown = (s.get(f"{_R}id", "") for s in _xml(archive, "ppt/presentation.xml").iter(f"{_P}sldId"))
    return list(dict.fromkeys(parts[i] for i in shown if i in parts))


def _pptx(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        slides = _slides(archive)
        texts, titles = [], []
        for name in slides:
            parts = [t.text or "" for t in _xml(archive, name).iter(f"{_A}t")]
            text = " ".join(p.strip() for p in parts if p.strip())
            texts.append(text)
            titles.append((parts[0].strip() if parts else "")[:120])
    return {"unit_kind": "slides", "units": len(slides), "headings": [t for t in titles if t][:20],
            "tables": 0, "text": "\n".join(texts)}  # fmt: skip


def _pdf(data: bytes, workdir: Path) -> dict[str, Any]:
    if not data.startswith(b"%PDF-"):
        raise Refused("not_a_pdf")
    source = workdir / "in.pdf"
    source.write_bytes(data)
    try:
        done = subprocess.run(  # noqa: S603 - a fixed program, our own work folder
            [str(PDFTOTEXT), "-enc", "UTF-8", "-eol", "unix", str(source), "-"],
            capture_output=True, timeout=PDF_SECONDS, check=False, env={}, cwd=workdir,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise Refused("pdf_timeout") from None
    except OSError:
        raise Refused("pdf_reader_unavailable") from None
    if done.returncode != 0:
        raise Refused("unreadable_pdf")
    text = done.stdout.decode("utf-8", errors="replace")
    pages = [p.strip() for p in text.split("\f")]
    if len(pages) > 1 and not pages[-1]:
        pages = pages[:-1]  # every page ends with a form feed, the last one too
    textless = [n for n, page in enumerate(pages, start=1) if not page]
    return {"unit_kind": "pages", "units": len(pages), "headings": [], "tables": 0,
            "pages": pages, "textless": textless[:MAX_PAGES],
            "text": "\n\n".join(pages)}  # fmt: skip


def _draw(source: Path, page: int, *options: str) -> bytes:
    try:
        done = subprocess.run(  # noqa: S603 - a fixed program, our own work folder
            [str(PDFTOPPM), "-q", "-f", str(page), "-l", str(page), "-singlefile", *options,
             str(source)],
            capture_output=True, timeout=PDF_SECONDS, check=False, env={}, cwd=source.parent,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise Refused("pdf_timeout") from None
    except OSError:
        raise Refused("pdf_reader_unavailable") from None
    if done.returncode != 0 or not done.stdout:
        raise Refused("unreadable_page")
    return done.stdout


def _blank(source: Path, page: int) -> bool:
    """Whether the page has (almost) one shade, so there is nothing to ask a model about."""
    grey = _draw(source, page, "-gray", "-scale-to", str(BLANK_PIXELS))
    head = re.match(rb"P5\s+\d+\s+\d+\s+255\s", grey)
    if head is None:
        raise Refused("unreadable_page")
    shades = grey[head.end() :]
    return not shades or max(shades) - min(shades) < BLANK_CONTRAST


def _page(data: bytes, workdir: Path, page: int) -> dict[str, Any]:
    if not data.startswith(b"%PDF-"):
        raise Refused("not_a_pdf")
    source = workdir / "in.pdf"
    source.write_bytes(data)
    if _blank(source, page):
        return {"blank": True, "png_b64": ""}
    png = _draw(source, page, "-png", "-scale-to", str(PICTURE_PIXELS))
    return {"blank": False, "png_b64": base64.b64encode(png).decode("ascii")}


def _photo(data: bytes, workdir: Path) -> dict[str, Any]:
    """A JPEG as a PNG, upright: wrapped as the only picture of a one-page PDF and drawn."""
    try:
        clean, info = sanitize_jpeg(data)
    except MediaRefused as refused:
        raise Refused(str(refused)) from None
    source = workdir / "in.pdf"
    source.write_bytes(_wrapped(clean, info))
    png = _draw(source, 1, "-png", "-scale-to", str(PICTURE_PIXELS))
    return {"blank": False, "png_b64": base64.b64encode(png).decode("ascii")}


def _wrapped(jpeg: bytes, info: JpegInfo) -> bytes:
    scale = 1000 / max(info.width, info.height)
    width, height = max(1.0, info.width * scale), max(1.0, info.height * scale)
    colours = "DeviceGray" if info.components == 1 else "DeviceRGB"
    drawing = f"q {width:.2f} 0 0 {height:.2f} 0 0 cm /I Do Q".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width:.2f} {height:.2f}] /Rotate {info.turn}"
        " /Contents 4 0 R /Resources << /XObject << /I 5 0 R >> >> >>".encode(),
        b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"\nendstream",
        f"<< /Type /XObject /Subtype /Image /Width {info.width} /Height {info.height} /ColorSpace "
        f"/{colours} /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >>\nstream\n"
        .encode() + jpeg + b"\nendstream",
    ]  # fmt: skip
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def _probe(home: str) -> dict[str, str]:
    """Test-only (``--probe``): what this confined process may do."""
    import socket

    outcome: dict[str, str] = {}

    def attempt(name: str, action: Any) -> None:
        try:
            action()
            outcome[name] = "allowed"
        except (OSError, subprocess.SubprocessError) as error:
            outcome[name] = f"blocked:{type(error).__name__}"

    def run(program: str, *extra: str) -> None:
        subprocess.run([program, *extra], check=True, capture_output=True, timeout=10, env={})  # noqa: S603

    attempt("run_pdftotext", lambda: run(str(PDFTOTEXT), "-v"))
    attempt("run_pdftoppm", lambda: run(str(PDFTOPPM), "-v"))
    attempt("run_other_program", lambda: run("/usr/bin/id"))
    attempt("run_shell", lambda: run("/bin/sh", "-c", "true"))
    attempt("tcp", lambda: socket.create_connection(("127.0.0.1", 5432), timeout=1))
    attempt("read_operator_folder", lambda: list((Path(home) / ".config/mcp-pel").iterdir()))
    attempt("read_passwd", lambda: Path("/etc/passwd").read_bytes())
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-document-extract")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--format", choices=FORMATS, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--probe-home", default="/nonexistent")
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):
        return _emit({"ok": False, "error": "parent_gone"})
    workdir = args.workdir.resolve()
    runtime = [
        Path(sys.base_prefix), Path(sys.prefix), Path(pel_core.__file__).resolve().parents[2],
        Path("/usr"), Path("/lib"), Path("/etc/ld.so.cache"), Path("/dev/urandom"),
    ]  # fmt: skip
    try:
        confine(
            read_only=runtime,
            read_write=[workdir, Path("/dev/null")],
            memory_mib=args.memory_mib,
            cpu_seconds=args.cpu_seconds,
            max_tasks=args.max_tasks,
            executables=[PROGRAMS[args.format], LOADER] if args.format in PROGRAMS else [],
        )
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})
    if args.probe:
        return _emit({"ok": True, "result": _probe(args.probe_home)})
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES * 2 + 1)  # base64 inside JSON
    try:
        message = json.loads(raw)
        data = base64.b64decode(message["data_b64"], validate=True)
        max_chars = int(message["max_chars"])
        page = int(message.get("page", 1))
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    if len(data) > MAX_INPUT_BYTES or not 0 < max_chars <= 200_000 or not 0 < page <= MAX_PAGES:
        return _emit({"ok": False, "error": "bad_input"})
    try:
        if args.format == "pdf-page":
            return _emit({"ok": True, "result": _page(data, workdir, page)})
        if args.format == "jpeg":
            return _emit({"ok": True, "result": _photo(data, workdir)})
        if args.format == "pdf":
            found = _pdf(data, workdir)
        else:
            found = {"docx": _docx, "xlsx": _xlsx, "pptx": _pptx}[args.format](data)
    except Refused as refused:
        return _emit({"ok": False, "error": str(refused)})
    except (zipfile.BadZipFile, KeyError, OSError, EOFError):
        return _emit({"ok": False, "error": "unreadable"})
    except MemoryError:
        return _emit({"ok": False, "error": "memory_limit"})
    text = str(found["text"])
    found["words"] = _words(text)
    found["truncated"] = len(text) > max_chars
    found["text"] = text[:max_chars]
    if "pages" in found:
        if message.get("by_page") is True:  # the pages instead of the joined text, same limit
            left, cut = max_chars, []
            for body in found["pages"][:MAX_PAGES]:
                cut.append(body[:left])
                left -= len(cut[-1])
            found["pages"], found["text"] = cut, ""
        else:
            del found["pages"]
    return _emit({"ok": True, "result": found})


if __name__ == "__main__":
    sys.exit(main())
