"""A person's own stored picture, sound or video as a browser response: for the managed viewer
and for previews in the workspace (ADR-0061). The caller has already decided that it may be shown.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from starlette.requests import Request
from starlette.responses import Response

CONTENT_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Disposition": "inline",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}
PLAYED = frozenset({"video/mp4", "audio/wav"})
"""What a browser's player fetches in byte ranges."""
_RANGE = re.compile(r"^bytes=(\d{1,12})-(\d{0,12})$")


def media_response(
    request: Request, data: bytes, media_type: str, headers: Mapping[str, str] = CONTENT_HEADERS
) -> tuple[Response, bool]:
    """The response, and whether it is the start of a view: players fetch media in ranges (Safari
    requires them), and only a view's first part is audited, not every range."""
    wanted = request.headers.get("range")
    if media_type not in PLAYED:
        return Response(data, media_type=media_type, headers=dict(headers)), True
    if wanted is None:
        return Response(data, media_type=media_type,
                        headers={**headers, "Accept-Ranges": "bytes"}), True  # fmt: skip
    match = _RANGE.fullmatch(wanted.strip())
    if match is None or int(match.group(1)) >= len(data):
        return Response(status_code=416, headers={
            **headers, "Content-Range": f"bytes */{len(data)}"}), False  # fmt: skip
    start = int(match.group(1))
    end = min(int(match.group(2) or len(data) - 1), len(data) - 1)
    part = {**headers, "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{len(data)}"}  # fmt: skip
    return Response(data[start : end + 1], status_code=206, headers=part,
                    media_type=media_type), start == 0  # fmt: skip
