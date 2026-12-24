"""W3 on this DGX Spark (ADR-0037): a knowledge graph built by the real Qwen4 in MCP-PEL's
Ollama from a synthetic document, queried, and used for a cited graph answer with real
embeddings (nomic-embed-text) and the real Qdrant. Records how many proposed facts the
grounding check kept. Opt-in: ``make spark-smoke``. Synthetic data only."""

from __future__ import annotations

import secrets
import subprocess
import time

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import Tokens, drop_collection, serve
from tests.services.test_p5_documents_device import index, run

pytestmark = pytest.mark.spark
REPORT = (
    "Synthetic organisation note.\n\n"
    "Maria Lopez is the director of the Bluefin project. The Bluefin project belongs to "
    "Acme Corp. Acme Corp is based in Lisbon. Jonas Berg works for Acme Corp as an engineer "
    "and reports to Maria Lopez.\n\n"
    "The Redfin project belongs to Northwind Ltd. Northwind Ltd is based in Oslo. "
    "Priya Shah leads the Redfin project. The Redfin budget is 75,000 euros."
)


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-ollama" in out.split()


def test_a_graph_from_the_real_model(real_settings: Settings, tokens: Tokens) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    collection = f"pel_device_{secrets.token_hex(4)}"
    vectors = QdrantStore(
        api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"), collection=collection
    )
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()},
                                 vectors=vectors)  # fmt: skip
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        document = index(live, token, REPORT)
        started = time.monotonic()
        built = run(live, token, "build_knowledge_graph", {"document_id": document})
        print(f"\nbuilt in {time.monotonic() - started:.0f} s (incl. cold start): {built}")
        assert built["entities"] >= 4
        assert built["relations"] >= 3

        around = live.call(token, "query_knowledge_graph", {"entity": "Acme Corp", "depth": 2})[
            "structuredContent"
        ]
        mine = [r for r in around["relations"] if r["document_id"] == document]
        print("around Acme Corp:", [(r["subject"], r["predicate"], r["object"]) for r in mine])
        assert mine
        for r in mine:  # every kept name occurs in the text (the grounding check)
            assert r["subject"].casefold() in REPORT.casefold()
            assert r["object"].casefold() in REPORT.casefold()

        started = time.monotonic()
        answer = run(live, token, "answer_from_graph",
                     {"question": "Which company does the Bluefin project belong to?"})  # fmt: skip
        print(f"graph answer ({time.monotonic() - started:.0f} s): {answer['answer']!r}, "
              f"grounded={answer['grounded']}, facts={len(answer['facts'])}, "
              f"citations={answer['citations']}")  # fmt: skip
        assert answer["facts"] or answer["sources"]
        if answer["answer"] is not None:
            assert answer["grounded"] is True
            assert "acme" in answer["answer"].lower()

        budget = run(live, token, "answer_from_graph", {"question": "What is the Redfin budget?"})
        print(f"number answer: {budget['answer']!r}, grounded={budget['grounded']}")
        if budget["answer"] is not None:
            assert "75,000" in budget["answer"] or "75000" in budget["answer"]

        gone = live.call(token, "delete_document", {"document_id": document})
        assert gone["structuredContent"]["deleted"] is True
    finally:
        next(server, None)
        drop_collection(real_settings, collection)
    assert not running()
