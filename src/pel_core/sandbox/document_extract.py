"""Reading documents inside a confined step (F1, ADR-0033): ``python -I -m
pel_core.sandbox.document_extract``.

Started by ``run_confined`` with an empty environment and a fresh work folder. It confines itself
(Landlock, seccomp, rlimits; no network at all) before it reads the document from stdin, then:

- **PDF**: writes the file into its work folder and runs ``/usr/bin/pdftotext`` (poppler, the DGX
  OS package; owner decision 2026-12-24) on it. That one program and its loader are the only
  files this process may execute, and only for a PDF; it inherits the same confinement.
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
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pel_core
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 48 * 1024 * 1024
PDFTOTEXT = Path("/usr/bin/pdftotext")
LOADER = Path("/usr/lib/aarch64-linux-gnu/ld-linux-aarch64.so.1")
FORMATS = ("pdf", "docx", "xlsx", "pptx")
MAX_PART_BYTES = 32 * 1024 * 1024
PDF_SECONDS = 60
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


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
        names = archive.namelist()
        if "xl/workbook.xml" not in names:
            raise Refused("not_a_workbook")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for item in _xml(archive, "xl/sharedStrings.xml").iter(f"{_S}si"):
                shared.append("".join(t.text or "" for t in item.iter(f"{_S}t")))
        workbook = _xml(archive, "xl/workbook.xml")
        titles = [str(s.get("name", ""))[:80] for s in workbook.iter(f"{_S}sheet")]
        sheets = sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d{1,4}\.xml", n))
        lines: list[str] = []
        for index, name in enumerate(sheets):
            title = titles[index] if index < len(titles) else f"Sheet {index + 1}"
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
    return {"unit_kind": "sheets", "units": len(sheets), "headings": titles[:20],
            "tables": len(sheets), "text": "\n".join(lines)}  # fmt: skip


def _pptx(data: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        slides = sorted(
            (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d{1,4}\.xml", n)),
            key=lambda n: int(re.findall(r"\d+", n)[-1]),
        )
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
    pages = text.split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return {"unit_kind": "pages", "units": len(pages), "headings": [], "tables": 0,
            "text": "\n\n".join(p.strip() for p in pages)}  # fmt: skip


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
            executables=[PDFTOTEXT, LOADER] if args.format == "pdf" else [],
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
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    if len(data) > MAX_INPUT_BYTES or not 0 < max_chars <= 200_000:
        return _emit({"ok": False, "error": "bad_input"})
    try:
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
    return _emit({"ok": True, "result": found})


if __name__ == "__main__":
    sys.exit(main())
