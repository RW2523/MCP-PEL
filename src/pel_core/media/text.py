"""Plain-text ingress check: UTF-8, no control characters other than tab and newlines."""

from __future__ import annotations

import unicodedata

from pel_core.media.png import MediaRefused

MAX_TEXT_BYTES = 1024 * 1024


def check_text(data: bytes) -> str:
    if len(data) > MAX_TEXT_BYTES:
        raise MediaRefused("too_large")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise MediaRefused("not_utf8") from None
    for character in text:
        if character in "\t\n\r":
            continue
        if unicodedata.category(character) in ("Cc", "Cf", "Cs", "Co"):
            # Control, format (bidi overrides, zero-width), surrogate and private-use characters
            # can hide instructions from a human reader.
            raise MediaRefused("control_characters")
    return text
