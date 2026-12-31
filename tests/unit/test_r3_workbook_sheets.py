"""A workbook's text stands under its own sheet names, and a deck's slides in their real order.

The reader sorted the sheet files as text (sheet10 before sheet2) and gave them the workbook's
names by position, so in a workbook of ten sheets or more, one that was reordered, or one with a
chart sheet, the rows of one sheet appeared under the name of another. The names now follow the
workbook's relations. The deck reader ordered slides by file name for the same reason.
"""

from __future__ import annotations

import base64
import io
import platform
import zipfile
from pathlib import Path
from typing import Any

import pytest
from tests.pptxtools import deck

from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.document_extract import _xlsx
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
confined = pytest.mark.skipif(
    platform.machine() != "aarch64" or platform.system() != "Linux" or landlock_abi() < 6,
    reason="confined steps run on Linux aarch64 with Landlock ABI >= 6 only",
)


def workbook(
    sheets: list[tuple[str, str | None]], relations: list[tuple[str, str, str]],
    parts: dict[str, str], mode: str = "",
) -> bytes:  # fmt: skip
    """(name, relation id) per sheet; (id, kind, target) per relation; part name -> one cell."""
    entries = "".join(
        f'<sheet name="{name}" sheetId="{i}"' + (f' r:id="{rid}"/>' if rid else "/>")
        for i, (name, rid) in enumerate(sheets, start=1)
    )
    links = "".join(
        f'<Relationship Id="{rid}" Type="{R}/{kind}" Target="{target}"{mode}/>'
        for rid, kind, target in relations
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets>{entries}</sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{PR}">{links}</Relationships>'
        )
        for name, cell in parts.items():
            z.writestr(
                name,
                f'<worksheet xmlns="{S}"><sheetData><row><c t="inlineStr"><is>'
                f"<t>{cell}</t></is></c></row></sheetData></worksheet>",
            )
    return out.getvalue()  # fmt: skip


def under(text: str) -> dict[str, list[str]]:
    """The lines that stand under each sheet name."""
    found: dict[str, list[str]] = {}
    name = ""
    for line in text.splitlines():
        if line.startswith("# "):
            name = line[2:]
            found[name] = []
        else:
            found[name].append(line)
    return found


def test_twelve_sheets_keep_their_own_names() -> None:
    numbers = range(1, 13)
    data = workbook(
        [(f"Month {n}", f"rId{n}") for n in numbers],
        [(f"rId{n}", "worksheet", f"worksheets/sheet{n}.xml") for n in numbers],
        {f"xl/worksheets/sheet{n}.xml": f"cell of month {n}" for n in numbers},
    )
    found = _xlsx(data)
    assert under(found["text"]) == {f"Month {n}": [f"cell of month {n}"] for n in numbers}
    assert found["units"] == 12
    assert found["headings"] == [f"Month {n}" for n in numbers]


def test_a_reordered_workbook_follows_its_relations_not_its_file_names() -> None:
    data = workbook(
        [("Salaries", "rId7"), ("Rooms", "rId3")],
        [("rId3", "worksheet", "/xl/worksheets/sheet1.xml"),  # absolute, as some programs write
         ("rId7", "worksheet", "worksheets/payroll.xml")],  # any file name is allowed
        {"xl/worksheets/sheet1.xml": "Room 4", "xl/worksheets/payroll.xml": "Pay 100"},
    )  # fmt: skip
    found = _xlsx(data)
    assert under(found["text"]) == {"Salaries": ["Pay 100"], "Rooms": ["Room 4"]}


def test_a_chart_sheet_does_not_move_the_names() -> None:
    data = workbook(
        [("Input", "rId1"), ("Chart", "rId2"), ("Result", "rId3")],
        [("rId1", "worksheet", "worksheets/sheet1.xml"),
         ("rId2", "chartsheet", "chartsheets/sheet1.xml"),
         ("rId3", "worksheet", "worksheets/sheet2.xml")],
        {"xl/worksheets/sheet1.xml": "in", "xl/worksheets/sheet2.xml": "out",
         "xl/chartsheets/sheet1.xml": "x"},
    )  # fmt: skip
    found = _xlsx(data)
    assert under(found["text"]) == {"Input": ["in"], "Chart (not read)": [], "Result": ["out"]}
    assert (found["units"], found["tables"]) == (2, 2)
    assert found["headings"] == ["Input", "Result"]


@pytest.mark.parametrize("target", [
    "worksheets/gone.xml", "../docProps/secret.xml", "/docProps/secret.xml", "../../etc/passwd",
    "worksheets/../../docProps/secret.xml", "", "http://127.0.0.1/sheet1.xml",
])  # fmt: skip
def test_a_sheet_whose_part_cannot_be_found_is_named_as_not_read(target: str) -> None:
    data = workbook(
        [("Lost", "rId1"), ("Kept", "rId2")],
        [("rId1", "worksheet", target), ("rId2", "worksheet", "worksheets/sheet2.xml")],
        {"xl/worksheets/sheet1.xml": "nobody's", "xl/worksheets/sheet2.xml": "kept",
         "docProps/secret.xml": "outside"},
    )  # fmt: skip
    found = _xlsx(data)
    assert under(found["text"]) == {"Lost (not read)": [], "Kept": ["kept"]}
    assert found["units"] == 1


def test_an_external_relation_or_a_missing_one_is_never_followed() -> None:
    parts = {"xl/worksheets/sheet1.xml": "one"}
    links = [("rId1", "worksheet", "worksheets/sheet1.xml")]
    external = _xlsx(workbook([("A", "rId1")], links, parts, mode=' TargetMode="External"'))
    assert under(external["text"]) == {"A (not read)": []}
    unnamed = _xlsx(workbook([("A", "rId9"), ("B", None), ("C", "rId1")], links, parts))
    assert under(unnamed["text"]) == {"A (not read)": [], "B (not read)": [], "C": ["one"]}


def test_two_names_for_one_part_read_it_once() -> None:
    parts = {"xl/worksheets/sheet1.xml": "one"}
    links = [("rId1", "worksheet", "worksheets/sheet1.xml")]
    found = _xlsx(workbook([("A", "rId1"), ("B", "rId1")], links, parts))
    assert under(found["text"]) == {"A": ["one"], "B (not read)": []}


def extract(work: Path, kind: str, data: bytes) -> dict[str, Any]:
    return run_confined(
        ["pel_core.sandbox.document_extract", "--format", kind],
        {"data_b64": base64.b64encode(data).decode(), "max_chars": 10_000},
        work_root=work, memory_mib=1024, cpu_seconds=60, max_tasks=16,
        cgroup=user_scopes_available(), timeout_seconds=90, should_cancel=lambda: False,
    )  # fmt: skip


@confined
def test_the_relations_are_read_with_the_same_care_as_every_part(tmp_path: Path) -> None:
    good = workbook([("A", "rId1")], [("rId1", "worksheet", "worksheets/sheet1.xml")],
                    {"xl/worksheets/sheet1.xml": "one"})  # fmt: skip
    assert "# A\none" in extract(tmp_path, "xlsx", good)["text"]
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(good)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            body = old.read(name)
            if name.endswith(".rels"):
                body = b'<!DOCTYPE r [<!ENTITY a "aaaa">]>' + body
            new.writestr(name, body)
    with pytest.raises(SandboxFailed, match="xml_declarations"):
        extract(tmp_path, "xlsx", out.getvalue())


@confined
def test_slides_follow_the_deck_not_the_file_names(tmp_path: Path) -> None:
    eleven = [(f"Slide {n}", "", "") for n in range(1, 12)]
    found = extract(tmp_path, "pptx", deck(eleven))
    assert found["headings"] == [title for title, _, _ in eleven]  # was right: sorted by number
    moved = (
        f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="257" r:id="rId2"/>'
        '<p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'
    )
    out = io.BytesIO()
    three = [("First", "", ""), ("Second", "", ""), ("Deleted", "", "")]
    with zipfile.ZipFile(io.BytesIO(deck(three))) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            new.writestr(name, moved if name == "ppt/presentation.xml" else old.read(name))
    found = extract(tmp_path, "pptx", out.getvalue())
    assert found["headings"] == ["Second", "First"]
    assert found["units"] == 2
