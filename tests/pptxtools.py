"""Synthetic .pptx files for tests (E5a): the minimal parts PowerPoint writes, built in memory."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
KIND = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _shape(text: str, placeholder: str | None = None) -> str:
    ph = f'<p:nvPr><p:ph type="{placeholder}"/></p:nvPr>' if placeholder else "<p:nvPr/>"
    return (f"<p:sp><p:nvSpPr>{ph}</p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p>"
            "</p:txBody></p:sp>")  # fmt: skip


def deck(
    slides: Sequence[tuple[str, str, str]],
    *,
    images: dict[int, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
) -> bytes:
    """(title, text, notes) per slide; ``images`` maps a slide number to a PNG on that slide."""
    images = images or {}
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="x"/>')
        ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, len(slides) + 1))
        z.writestr("ppt/presentation.xml",
                   f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}</p:sldIdLst>'
                   "</p:presentation>")  # fmt: skip
        rels = "".join(
            f'<Relationship Id="rId{i}" Type="{KIND}/slide" Target="slides/slide{i}.xml"/>'
            for i in range(1, len(slides) + 1)
        )
        z.writestr(
            "ppt/_rels/presentation.xml.rels", f'<Relationships xmlns="{PR}">{rels}</Relationships>'
        )
        for i, (title, text, notes) in enumerate(slides, start=1):
            body = _shape(title, "title") + (_shape(text) if text else "")
            z.writestr(f"ppt/slides/slide{i}.xml",
                       f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>{body}</p:spTree>'
                       "</p:cSld></p:sld>")  # fmt: skip
            notes_target = f"../notesSlides/notesSlide{i}.xml"
            slide_rels = f'<Relationship Id="rN" Type="{KIND}/notesSlide" Target="{notes_target}"/>'
            z.writestr(f"ppt/notesSlides/notesSlide{i}.xml",
                       f'<p:notes xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>{_shape(notes)}'
                       "</p:spTree></p:cSld></p:notes>")  # fmt: skip
            if i in images:
                z.writestr(f"ppt/media/image{i}.png", images[i])
                slide_rels += (
                    f'<Relationship Id="rI" Type="{KIND}/image" Target="../media/image{i}.png"/>'
                )
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels",
                       f'<Relationships xmlns="{PR}">{slide_rels}</Relationships>')  # fmt: skip
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return out.getvalue()
