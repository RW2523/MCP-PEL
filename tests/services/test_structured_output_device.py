"""ADR-0047 on this DGX Spark: ``generate_structured_output`` with the real Qwen4 in MCP-PEL's own
Ollama. Three small synthetic texts, each with its own schema: the shape is judged by code, the
facts by this test. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import json
import time
from typing import Any

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve
from tests.services.test_f1_documents_device import finish
from tests.services.test_p5_vision_device import running

pytestmark = pytest.mark.spark


def closed(**properties: Any) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": list(properties),
            "properties": properties}  # fmt: skip


WORD, COUNT = {"type": "string"}, {"type": "integer", "minimum": 0}
CASES: list[tuple[str, dict[str, Any], dict[str, Any]]] = [
    ("Synthetic: the blue crate holds 12 lamps.", closed(colour=WORD, lamps=COUNT),
     {"colour": "blue", "lamps": 12}),
    ("Synthetic order 81: 3 chairs and 2 desks. The customer said it is urgent. Set priority.",
     closed(order=COUNT, priority={"type": "string", "enum": ["low", "normal", "high"]},
            items={"type": "array", "maxItems": 5, "items": closed(name=WORD, quantity=COUNT)}),
     {"order": 81, "priority": "high",
      "items": [{"name": "chairs", "quantity": 3}, {"name": "desks", "quantity": 2}]}),
    ("Synthetic note: Priya Shah leads the Redfin project. No end date was given.",
     closed(leader=WORD, project=WORD, end_date={"type": ["string", "null"]}),
     {"leader": "Priya Shah", "project": "Redfin", "end_date": None}),
]  # fmt: skip


def plain(value: Any) -> Any:
    """Spelling the model may choose freely: letter case and a plural s."""
    if isinstance(value, str):
        return value.casefold().removesuffix(" project").rstrip("s")
    if isinstance(value, list):
        return [plain(v) for v in value]
    return {k: plain(v) for k, v in value.items()} if isinstance(value, dict) else value


def test_the_real_model_fits_the_callers_schema(real_settings: Settings, tokens: Tokens) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "employee-a")
        results = []
        for prompt, schema, expected in CASES:
            started = time.monotonic()
            body = live.call(token, "generate_structured_output", {
                "prompt": prompt, "json_schema": json.dumps(schema), "max_tokens": 400,
            })["structuredContent"]  # fmt: skip
            done = finish(live, token, body)
            print(f"\n{time.monotonic() - started:.0f} s: {done}")
            results.append((done, expected))
        for done, expected in results:
            assert done["state"] == "succeeded", done
            assert done["result"]["valid"] is True, done
            assert plain(json.loads(done["result"]["output_json"])) == plain(expected)
    finally:
        server.close()
    assert not running()
