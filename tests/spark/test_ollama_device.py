"""Device test for MCP-PEL's Ollama on this DGX Spark. Opt-in: ``make spark-smoke``.

Starts the reviewed container, checks model identity, text, vision and embeddings on the GPU,
checks refusals and the missing internet route, and stops it. Synthetic prompts only.
"""

from __future__ import annotations

import base64
import struct
import subprocess
import zlib
from collections.abc import Iterator

import pytest

from pel_core.adapters import AdapterRefused
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.jobs.grants import SignedGrant

pytestmark = pytest.mark.spark
GRANT = SignedGrant(grant_id="xg-device", key_id="k", body_canonical="{}", signature="s")


def red_png() -> str:
    raw = b"".join(b"\x00" + bytes((220, 20, 20)) * 32 for _ in range(32))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    image = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(image).decode()


@pytest.fixture(scope="module")
def ollama() -> Iterator[OllamaAdapter]:
    adapter = OllamaAdapter()
    adapter.start()
    try:
        yield adapter
    finally:
        adapter.stop()


def test_identity_text_vision_embeddings(ollama: OllamaAdapter) -> None:
    assert ollama.health().healthy
    assert ollama.verified_models() == {"qwen4:35b-a3b", "nomic-embed-text:latest"}
    text = ollama.execute(
        "ollama.chat",
        {
            "model": "qwen4:35b-a3b",
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "What is 12*17? Reply with the number."}],
        },
        GRANT,
    )
    assert "204" in text.output["text"]
    vision = ollama.execute(
        "ollama.chat",
        {
            "model": "qwen4:35b-a3b",
            "max_tokens": 8,
            "messages": [
                {
                    "role": "user",
                    "content": "What single colour fills this image? One word.",
                    "images": [red_png()],
                }
            ],
        },
        GRANT,
    )
    assert "red" in vision.output["text"].lower()
    vectors = ollama.execute(
        "ollama.embed", {"model": "nomic-embed-text:latest", "input": ["a", "b"]}, GRANT
    )
    assert [len(v) for v in vectors.output["embeddings"]] == [768, 768]


def test_refusals_on_the_device(ollama: OllamaAdapter) -> None:
    with pytest.raises(AdapterRefused, match="model_not_allowed"):
        ollama.execute(
            "ollama.chat",
            {"model": "llama3.1:latest", "messages": [{"role": "user", "content": "x"}]},
            GRANT,
        )


PYTHON_IMAGE = "python@sha256:" + (
    "4c47124a8391cb7a9f571164147d154777cf012a4ece5f86097130d7a4478111"  # pragma: allowlist secret
)


def test_the_container_cannot_reach_the_internet(ollama: OllamaAdapter) -> None:
    result = subprocess.run(
        ["docker", "exec", "mcp-pel-ollama", "ollama", "pull", "tinyllama"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode != 0
    output = (result.stdout + result.stderr).lower()
    # Since P7 the name lookup fails first (dead resolver); before, the connection timed out.
    assert "lookup registry.ollama.ai" in output or "timeout" in output or "read-only" in output
    # And with DNS out of the way, there is still no route: a direct connection to an address
    # from the same network fails (the official Python image already on this Spark).
    probe = subprocess.run(  # noqa: S603 - fixed argv
        ["docker", "run", "--rm", "--network", "mcp-pel-noegress", "--dns", "127.0.0.1",  # noqa: S607
         "--entrypoint", "python3", PYTHON_IMAGE,
         "-c", "import socket\ntry:\n    socket.create_connection(('1.1.1.1', 443), timeout=5)\n"
         "    print('OPEN')\nexcept OSError as e:\n    print('blocked', type(e).__name__)"],
        capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert probe.stdout.strip().startswith("blocked"), probe.stdout + probe.stderr
