"""A made-up private application for tests (ADR-0052): an order list on 127.0.0.1:18990."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "private_apis"
PORT = 18990
KEY = "made-up-shop-key"


class Shop:
    def __init__(self) -> None:
        self.seen: list[tuple[str, str, Any, str | None]] = []
        self.created = 0


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


@contextmanager
def running_shop() -> Iterator[Shop]:
    shop = Shop()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:
            pass

        def _say(self, status: int, body: Any, **headers: str) -> None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            for name, value in {"Content-Length": str(len(data)), **headers}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def _note(self, body: Any = None) -> bool:
            key = self.headers.get("X-Shop-Key")
            shop.seen.append((self.command, self.path, body, key))
            if key != KEY:
                self._say(401, {"error": "key"})
            return key == KEY

        def do_GET(self) -> None:
            if not self._note():
                return
            reference = self.path.split("?")[0].removeprefix("/v1/orders").strip("/")
            if not reference:
                self._say(200, [{"reference": "A-1", "customer": "Jane Doe"}])
            elif reference == "missing":
                self._say(404, {"error": "none"})
            elif reference == "moved":
                self._say(302, b"", Location="http://127.0.0.1:54329/")
            elif reference == "keyback":
                self._say(200, {"reference": KEY})
            elif reference == "page":
                self._say(200, b"<html>")
            elif reference == "huge":
                self._say(200, {"reference": "x" * 300_000})
            elif reference == "wrong":
                self._say(200, {"reference": 7})
            else:
                self._say(200, {"reference": reference, "total": 12.5,
                                "customer_email": "jane@example.test",
                                "lines": [{"article": "cup", "margin": 4}]})  # fmt: skip

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not self._note(body):
                return
            shop.created += 1
            if body["article"] == "slow":
                time.sleep(4)
            self._say(201, {"reference": f"A-{shop.created + 1}", "internal": True})

    server = _Server(("127.0.0.1", PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield shop
    finally:
        server.shutdown()
        server.server_close()


def key_folder(folder: Path, key: str = KEY) -> Path:
    path = folder / "private_api_synthetic_shop"
    path.write_text(key + "\n")
    path.chmod(0o600)
    return folder
