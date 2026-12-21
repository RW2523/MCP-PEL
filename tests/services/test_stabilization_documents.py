"""A document that could not be embedded leaves nothing behind (R51, second audit).

The handler registered the document before embedding it, so an embedding failure (or a memory
wait that requeued the job) left a visible document with no chunks, one more on every retry.
"""

from __future__ import annotations

import base64

import httpx2
import pytest
from sqlalchemy import Engine, text

from tests.services.conftest import LiveReal, Tokens
from tests.services.test_p5_documents import (  # noqa: F401  (fixtures)
    FakeOllama,
    finish,
    live_docs,
    ollama,
    vectors,
)

pytestmark = pytest.mark.services


def test_an_embedding_failure_registers_no_document(
    live_docs: LiveReal,  # noqa: F811  (a pytest fixture)
    ollama: FakeOllama,  # noqa: F811
    tokens: Tokens,
    app_engine: Engine,
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    artifact = live_docs.call(token, "store_artifact", {
        "media_type": "text/plain", "label": "L2",
        "content_base64": base64.b64encode(b"Travel: hotels up to 180 euros.").decode(),
    })["structuredContent"]["artifact_id"]  # fmt: skip
    original = ollama.__call__

    def broken(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/embed":
            return httpx2.Response(500, json={"error": "out of memory"})
        return original(request)

    ollama.__class__ = type("BrokenOllama", (FakeOllama,), {"__call__": lambda self, r: broken(r)})
    body = finish(live_docs, token, live_docs.call(
        token, "index_document", {"artifact_id": artifact})["structuredContent"])  # fmt: skip
    assert body["state"] == "failed"
    with app_engine.connect() as db:
        rows = db.execute(text("SELECT count(*) FROM pel.documents WHERE artifact_id = :a"),
                          {"a": artifact}).scalar_one()  # fmt: skip
    assert rows == 0  # before the fix: a registered document with zero chunks
