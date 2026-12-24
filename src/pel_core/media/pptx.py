"""PowerPoint files entering the private boundary (E5a, ADR-0025): checked as a zip, never parsed.

A ``.pptx`` is a zip of XML parts. When one is stored, only the zip's directory is read:
- it must open as a zip and hold ``[Content_Types].xml`` and ``ppt/presentation.xml``;
- at most ``MAX_ENTRIES`` entries, none encrypted, none with an absolute path, ``..``, a
  backslash or a control character in its name;
- every entry at most ``MAX_ENTRY_BYTES`` uncompressed, all together at most ``MAX_TOTAL_BYTES``,
  and no entry compressed more than ``MAX_RATIO`` times (zip bombs).

The XML itself is parsed only inside the confined sandbox (``pel_core.presentations``).
"""

from __future__ import annotations

import io
import zipfile

from pel_core.media.png import MediaRefused

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
MAX_ENTRIES = 2_000
MAX_ENTRY_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 128 * 1024 * 1024
MAX_RATIO = 200
REQUIRED = ("[Content_Types].xml", "ppt/presentation.xml")


def safe_entry_name(name: str) -> bool:
    return not (
        not name or name.startswith("/") or "\\" in name or ".." in name.split("/")
        or any(ord(c) < 32 for c in name) or len(name) > 300
    )  # fmt: skip


def check_pptx(data: bytes) -> list[zipfile.ZipInfo]:
    """The zip's entries, if the file may be stored as a presentation. Raises MediaRefused."""
    return check_ooxml(data, REQUIRED, "not a presentation")


def check_ooxml(
    data: bytes, required: tuple[str, ...], kind: str = "not the expected document"
) -> list[zipfile.ZipInfo]:
    """The zip's entries, if it is an Office Open XML file holding ``required`` (F1 uses this
    for Word and Excel files too). Raises MediaRefused."""
    if not data.startswith(b"PK\x03\x04"):
        raise MediaRefused("not a zip")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError, EOFError):
        raise MediaRefused("unreadable zip") from None
    if not 0 < len(entries) <= MAX_ENTRIES:
        raise MediaRefused("too many entries")
    names = {entry.filename for entry in entries}
    if len(names) != len(entries) or not all(part in names for part in required):
        raise MediaRefused(kind)
    total = 0
    for entry in entries:
        if not safe_entry_name(entry.filename) or entry.flag_bits & 0x1:
            raise MediaRefused("unsafe entry")
        if entry.file_size > MAX_ENTRY_BYTES:
            raise MediaRefused("entry too large")
        if entry.file_size and not entry.compress_size:
            raise MediaRefused("compression ratio")
        if entry.compress_size and entry.file_size / entry.compress_size > MAX_RATIO:
            raise MediaRefused("compression ratio")
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise MediaRefused("compression method")
        total += entry.file_size
    if total > MAX_TOTAL_BYTES:
        raise MediaRefused("too large uncompressed")
    return entries
