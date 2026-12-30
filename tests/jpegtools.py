"""Two tiny synthetic JPEG files and a scanned PDF for tests (ADR-0049). No real pictures.

Both show the words INVOICE 42, drawn from ``tests.doctools.pdf`` with poppler's ``pdftoppm -jpeg``.
"""

from __future__ import annotations

import base64
import struct
import zlib

from pel_core.media import sanitize_jpeg

BASELINE = base64.b64decode(  # 232 x 300, the words near the top
    "/9j/4AAQSkZJRgABAQEAGwAbAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkS"  # pragma: allowlist secret
    "Ew8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJ"  # pragma: allowlist secret
    "CQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"  # pragma: allowlist secret
    "MjIyMjIyMjIyMjIyMjL/wAARCAEsAOgDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEA"  # pragma: allowlist secret
    "AAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIh"  # pragma: allowlist secret
    "MUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6"  # pragma: allowlist secret
    "Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZ"  # pragma: allowlist secret
    "mqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx"  # pragma: allowlist secret
    "8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"  # pragma: allowlist secret
    "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAV"  # pragma: allowlist secret
    "YnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hp"  # pragma: allowlist secret
    "anN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPE"  # pragma: allowlist secret
    "xcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD3"  # pragma: allowlist secret
    "+iiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKA"  # pragma: allowlist secret
    "CiiigAooooAKKKKACiiigAoorJ1fxDZ6Lc2sF2s3+kbiHRQVQLjLNzwBnJPYA0Aa"  # pragma: allowlist secret
    "1FYUnizT4YpHkjuF2MRt2AlgFdtwAPT9249cjGOlEnim2guGtrizvIboAEQMELHL"  # pragma: allowlist secret
    "Iq4IYr8zSADnHBzjFAG7RWKPEkA1OHT5bS4huZFVtkrxKVBZlHBfLfcJ+XdwR60t"  # pragma: allowlist secret
    "74ls7OW9jENxObNUaYxKu1Qwc9WIHGw59yAMnigDZopAcgEd/WloAKKKKACiiigA"  # pragma: allowlist secret
    "ooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAqpc6ZZ3l3b3VxCJJ"  # pragma: allowlist secret
    "rcMIyScAMMNx0Ocd6t0UAZMfhrR4okjWyXYls9oAXY/umOSpyeee55GTjqaP+Eb0"  # pragma: allowlist secret
    "tizPDJJI3WWSeRn6qR8xbIIKIQexGRyTWtRQBmw6FYQXK3EYuFmAALC6l+fDMw3f"  # pragma: allowlist secret
    "NhuWbrnrjpUdx4Y0e5unumsljuHdXaWB2hZmUsQSUIycux9zg9hjWooAAMAD0ooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooo"  # pragma: allowlist secret
    "oAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKAP/9k="  # pragma: allowlist secret
)
PROGRESSIVE = base64.b64decode(  # 110 x 40
    "/9j/4AAQSkZJRgABAQEAKAAoAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEycc"  # pragma: allowlist secret
    "HhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpRUk//2wBDAQ4O"  # pragma: allowlist secret
    "DhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09P"  # pragma: allowlist secret
    "T09PT09PT09PT09PT0//wgARCAAoAG4DASIAAhEBAxEB/8QAGAABAQEBAQAAAAAA"  # pragma: allowlist secret
    "AAAAAAAAAAQFAQb/xAAUAQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIQAxAAAAH0"  # pragma: allowlist secret
    "4AAAAAAAOJJTVZXTU5lVlfce8pAAAAAAAAB//8QAHhAAAgMAAQUAAAAAAAAAAAAA"  # pragma: allowlist secret
    "AQIAAxEEEhMwQFD/2gAIAQEAAQUC+Ds0QEHw8gEwVNuM06SXIXs0THDUDK/S/8QA"  # pragma: allowlist secret
    "FBEBAAAAAAAAAAAAAAAAAAAAQP/aAAgBAwEBPwEv/8QAFBEBAAAAAAAAAAAAAAAA"  # pragma: allowlist secret
    "AAAAQP/aAAgBAgEBPwEv/8QAJxAAAQMDAgQHAAAAAAAAAAAAAQACAxESITFBEzBA"  # pragma: allowlist secret
    "UVBhsbLT8PH/2gAIAQEABj8C8C1WDyWUFcn2lNiINlhoeyEkrDqLhTb9VY2kNu7e"  # pragma: allowlist secret
    "Ryi1sTr+GQcfao/HapDLHdUN0zuselOj/8QAIxABAAICAQMEAwAAAAAAAAAAAREx"  # pragma: allowlist secret
    "ACFBQFFxMGGBkaGx8P/aAAgBAQABPyHrpC8k7mSd8AgiQ1lmmr9soB8PomyoSQY/"  # pragma: allowlist secret
    "mChRr4wHSLa0HjnacZHMRXeyH1iiQKTIYrycgUOKX73iotIkLLWiv7nBMla3jvge"  # pragma: allowlist secret
    "Oj//2gAMAwEAAgADAAAAEAAAAAAAAILFJAAAAAAAAAP/xAAUEQEAAAAAAAAAAAAA"  # pragma: allowlist secret
    "AAAAAABA/9oACAEDAQE/EC//xAAUEQEAAAAAAAAAAAAAAAAAAABA/9oACAECAQE/"  # pragma: allowlist secret
    "EC//xAAhEAEBAAICAQQDAAAAAAAAAAABEQAhMVFBIEBhgXGh8f/aAAgBAQABPxD3"  # pragma: allowlist secret
    "zBQXtxMFIeN84haCFa8GJBcgdODJKd37dZX0fMGZTezW3BEo0fXutlQwQL9oflMZ"  # pragma: allowlist secret
    "rZweLe+FCnxOnFYxtSRr5C3DYDg5QZUQnQaNmzafOUZkApKmbdFvOGEBn2bz/DLu"  # pragma: allowlist secret
    "bIqxikCUjo2OJdBeJEpQVBdez//Z"  # pragma: allowlist secret
)
SECRET = b"GPS 38.7223 N 9.1393 W"


def segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def exif(orientation: int, order: str = ">") -> bytes:
    """An EXIF segment as a phone writes it: the orientation among other, private, facts."""
    magic = b"MM\x00*" if order == ">" else b"II*\x00"
    entries = [(0x010E, 2, len(SECRET), 50), (0x0112, 3, 1, orientation)]
    body = magic + struct.pack(f"{order}IH", 8, len(entries))
    for tag, kind, count, value in entries:
        last = struct.pack(f"{order}HH", value, 0) if kind == 3 else struct.pack(f"{order}I", value)
        body += struct.pack(f"{order}HHI", tag, kind, count) + last
    return segment(0xE1, b"Exif\x00\x00" + body.ljust(50, b"\x00") + SECRET)


def with_segments(jpeg: bytes, *segments: bytes) -> bytes:
    return jpeg[:2] + b"".join(segments) + jpeg[2:]


def scanned_pdf(pages: list[bytes | str | None]) -> bytes:
    """A PDF whose pages are a picture (JPEG bytes), a line of text, or empty."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b""]
    objects[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    kids = []
    for page in pages:
        number = len(objects) + 1
        kids.append(f"{number} 0 R")
        drawing, extra = b"", b""
        if isinstance(page, str):
            drawing = f"BT /F1 18 Tf 72 700 Td ({page}) Tj ET".encode()
        elif page is not None:
            drawing = b"q 612 0 0 792 0 0 cm /I Do Q"
            extra = f"/XObject << /I {number + 2} 0 R >>".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {number + 1} 0 R "
            "/Resources << /Font << /F1 3 0 R >> ".encode()
            + extra
            + b" >> >>"
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(drawing) + drawing + b"\nendstream")
        if isinstance(page, bytes):
            _, info = sanitize_jpeg(page)
            objects.append(
                b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n"
                % (info.width, info.height, len(page))
                + page + b"\nendstream"
            )  # fmt: skip
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\n" % (len(objects) + 1)
    out += b"startxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def rows(png: bytes) -> list[bytes]:
    """The pixel rows of an 8-bit PNG without interlace (enough to see where the ink is)."""
    width, height, _, colour = struct.unpack(">IIBB", png[16:26])
    channels = {0: 1, 2: 3, 6: 4}[colour]
    data, position = b"", 8
    while position < len(png):
        (length,) = struct.unpack(">I", png[position : position + 4])
        if png[position + 4 : position + 8] == b"IDAT":
            data += png[position + 8 : position + 8 + length]
        position += 12 + length
    raw, size, out = zlib.decompress(data), width * channels, []
    before = bytes(size)
    for y in range(height):
        kind, line = raw[y * (size + 1)], bytearray(raw[y * (size + 1) + 1 : (y + 1) * (size + 1)])
        for x in range(size):
            left = line[x - channels] if x >= channels else 0
            up, corner = before[x], before[x - channels] if x >= channels else 0
            guess = left + up - corner
            near = min((left, up, corner), key=lambda v: abs(guess - v))
            line[x] = (line[x] + (0, left, up, (left + up) // 2, near)[kind]) & 255
        before = bytes(line)
        out.append(before)
    return out
