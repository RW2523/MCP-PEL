"""``extract_presentation`` (E5a, ADR-0025): a stored .pptx, read inside the confined sandbox.

The gateway never parses the presentation's XML. It hands the file to MCP-PEL's confined
sandbox, where ``EXTRACTOR`` runs:
- no network, no host files, memory and time caps;
- any part with a DOCTYPE or ENTITY declaration is refused;
- it returns, as bounded JSON, each slide's title, text, speaker notes and the names of its PNG
  pictures.

The gateway then copies at most ``MAX_IMAGES`` of those pictures out of the zip. Each must be a
plain ``ppt/media/*.png`` entry of bounded size. Each passes the same PNG check as an upload (its
metadata stripped) and is stored as the owner's private artifact with the deck's label, so
``analyze_image`` can describe it. Decks above L2 are refused: their content may not be released
to an MCP host.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Mapping
from datetime import timedelta
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.agents.openshell import SandboxCanceled, SandboxError
from pel_core.artifacts import ArtifactRefused, ArtifactStore, QuotaExceeded
from pel_core.coding.testrun import WorkspaceSandbox as Sandbox
from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.media import PPTX, MediaRefused, sanitize_png
from pel_core.media.pptx import safe_entry_name
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

EXTRACT_PRESENTATION = "extract_presentation"
REVIEWABLE_LABELS = frozenset({"L0", "L1", "L2"})
MAX_SLIDES = 40
MAX_IMAGES = 3
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_TTL = timedelta(days=1)

EXTRACTOR = r"""
import json, posixpath, zipfile
import xml.etree.ElementTree as ET
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_PART = 4 * 1024 * 1024
MAX_SLIDES = inputs["max_slides"]
deck = zipfile.ZipFile("deck.pptx")
names = set(deck.namelist())

def load(name):
    info = deck.getinfo(name)
    if info.file_size > MAX_PART:
        raise ValueError("part too large")
    data = deck.read(name)
    lowered = data.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ValueError("dtd")  # no entities, no external references, ever
    return ET.fromstring(data)

def words(root):
    return " ".join((t.text or "").strip() for t in root.iter(A + "t") if (t.text or "").strip())

def relations(path):
    rels = posixpath.join(posixpath.dirname(path), "_rels", posixpath.basename(path) + ".rels")
    if rels not in names:
        return []
    found = []
    for rel in load(rels).iter(PR + "Relationship"):
        kind = (rel.get("Type") or "").rsplit("/", 1)[-1]
        folder = posixpath.dirname(path)
        target = posixpath.normpath(posixpath.join(folder, rel.get("Target") or ""))
        found.append((rel.get("Id"), kind, target))
    return found

targets = {rid: target for rid, _, target in relations("ppt/presentation.xml")}
order = [targets.get(s.get(R + "id")) for s in load("ppt/presentation.xml").iter(P + "sldId")]
slides = []
for number, path in enumerate(order[:MAX_SLIDES], start=1):
    if not path or not path.startswith("ppt/slides/") or path not in names:
        continue
    root = load(path)
    title, texts = "", []
    for shape in root.iter(P + "sp"):
        text = words(shape)
        if not text:
            continue
        placeholder = shape.find(".//" + P + "ph")
        is_title = placeholder is not None and placeholder.get("type") in ("title", "ctrTitle")
        if is_title and not title:
            title = text
        else:
            texts.append(text)
    notes, images = "", []
    for _, kind, target in relations(path):
        if kind == "notesSlide" and target in names:
            notes = words(load(target))
        elif kind == "image" and target.startswith("ppt/media/"):
            png = target.lower().endswith(".png")
            if png and target in names and target not in images:
                images.append(target)
    slides.append({"number": number, "title": title[:200], "text": " | ".join(texts)[:800],
                   "notes": notes[:400], "images": images[:5]})
budget = 14000
for width in (800, 400, 200, 100, 0):
    for slide in slides:
        slide["text"], slide["notes"] = slide["text"][:width], slide["notes"][:width // 2]
    if len(json.dumps(slides)) <= budget:
        break
result = {"slide_count": len(order), "slides": slides, "truncated": len(order) > MAX_SLIDES}
"""


class ExtractRequest(Contract):
    artifact_id: Annotated[str, Field(pattern=r"^art-[0-9a-f]{32}$")]


def _refused() -> PelError:
    return PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)


def _clean_slides(raw: object) -> list[dict[str, Any]] | None:
    """The sandbox's answer, re-typed field by field; anything unexpected is refused."""
    if not isinstance(raw, list) or len(raw) > MAX_SLIDES:
        return None
    slides = []
    for item in raw:
        if not isinstance(item, Mapping):
            return None
        number, images = item.get("number"), item.get("images")
        fields = [item.get(k) for k in ("title", "text", "notes")]
        if not isinstance(number, int) or not all(isinstance(f, str) for f in fields):
            return None
        if not isinstance(images, list) or not all(isinstance(i, str) for i in images):
            return None
        slides.append({"number": number, "title": str(fields[0])[:200],
                       "text": str(fields[1])[:800], "notes": str(fields[2])[:400],
                       "images": [i for i in images if safe_entry_name(i)][:5]})  # fmt: skip
    return slides


class PresentationTools:
    def __init__(self, artifacts: ArtifactStore, sandbox: Sandbox) -> None:
        self._artifacts = artifacts
        self._sandbox = sandbox

    def extract_presentation(self, ctx: TrustedContext, arguments: Any) -> dict[str, JsonValue]:
        artifact_id = parse_arguments(ExtractRequest, arguments).artifact_id
        record = self._artifacts.describe(ctx, artifact_id)
        if record is None or record.media_type != PPTX:
            raise _refused()  # someone else's, gone, or not a presentation: indistinguishable
        if record.label not in REVIEWABLE_LABELS:
            raise PelError(ErrorCode.RELEASE_DENIED, ReasonCode.RELEASE_NOT_AUTHORIZED)
        data = self._artifacts.read(ctx, artifact_id)  # owner-scoped, digest checked
        if data is None:
            raise _refused()
        try:
            outcome = self._sandbox.run(
                EXTRACTOR, {"max_slides": MAX_SLIDES}, timeout_seconds=30, memory_mib=512,
                files={"deck.pptx": data},
            )  # fmt: skip
        except (SandboxError, SandboxCanceled):
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.INTERNAL_FAILURE) from None
        value = outcome.value if outcome.ok else None
        slides = _clean_slides(value.get("slides") if isinstance(value, Mapping) else None)
        count = value.get("slide_count") if isinstance(value, Mapping) else None
        if slides is None or not isinstance(count, int):
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)  # not a usable deck
        stored = self._store_images(ctx, data, slides, record.label)
        shown: list[JsonValue] = []
        for slide in slides:
            ids: list[JsonValue] = [stored[i] for i in slide["images"] if i in stored]
            shown.append({"number": slide["number"], "title": slide["title"], "text": slide["text"],
                          "notes": slide["notes"], "image_ids": ids})  # fmt: skip
        image_ids: list[JsonValue] = list(dict.fromkeys(stored.values()))
        return {
            "result": {
                "artifact_id": artifact_id,
                "slide_count": count,
                "truncated": bool(value.get("truncated")) if isinstance(value, Mapping) else False,
                "slides": shown,
                "image_ids": image_ids,
                "first_image_id": str(image_ids[0]) if image_ids else "",
                "label": record.label,
            }
        }

    def slide_text(self, ctx: TrustedContext, artifact_id: str) -> str | None:
        """The deck's slides as plain text, for its owner in the managed viewer (human only, never
        MCP). Parsed by the same confined extractor; no picture is stored. None when it is not
        the owner's readable deck or cannot be parsed."""
        record = self._artifacts.describe(ctx, artifact_id)
        if record is None or record.media_type != PPTX:
            return None
        data = self._artifacts.read(ctx, artifact_id)  # owner-scoped, digest checked
        if data is None:
            return None
        try:
            outcome = self._sandbox.run(
                EXTRACTOR, {"max_slides": MAX_SLIDES}, timeout_seconds=30, memory_mib=512,
                files={"deck.pptx": data},
            )  # fmt: skip
        except (SandboxError, SandboxCanceled):
            return None
        value = outcome.value if outcome.ok else None
        slides = _clean_slides(value.get("slides") if isinstance(value, Mapping) else None)
        if slides is None:
            return None
        lines: list[str] = []
        for slide in slides:
            lines.append(f"Slide {slide['number']}: {slide['title']}")
            if slide["text"]:
                lines.append(slide["text"])
            if slide["notes"]:
                lines.append(f"Notes: {slide['notes']}")
            lines.append("")
        return "\n".join(lines)

    def _store_images(
        self, ctx: TrustedContext, data: bytes, slides: list[dict[str, Any]], label: str
    ) -> dict[str, str]:
        wanted = list(dict.fromkeys(i for s in slides for i in s["images"]))[:MAX_IMAGES]
        stored: dict[str, str] = {}
        with zipfile.ZipFile(io.BytesIO(data)) as deck:  # checked as a zip when it was stored
            for name in wanted:
                if not name.startswith("ppt/media/") or not name.lower().endswith(".png"):
                    continue
                try:
                    info = deck.getinfo(name)
                except KeyError:
                    continue
                if info.file_size > MAX_IMAGE_BYTES:
                    continue
                try:
                    image, _ = sanitize_png(deck.read(name))
                    record = self._artifacts.put(
                        ctx, image, media_type="image/png", label=label,  # type: ignore[arg-type]
                        ttl=IMAGE_TTL,
                    )  # fmt: skip
                except (MediaRefused, QuotaExceeded, ArtifactRefused, zipfile.BadZipFile):
                    continue
                stored[name] = record.id
        return stored
