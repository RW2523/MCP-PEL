"""Strict-local is enforced, not decorative (stabilization R11).

Before the fix ``PEL_STRICT_LOCAL`` was defined but never read: setting it to ``false`` changed
nothing and nothing said so. Now ``false`` refuses to start, and every client that could carry
data off the Spark refuses a non-loopback address.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import VllmAdapter
from pel_core.agents.openshell import OpenShellConfig
from pel_core.inference.openai_compat import OpenAICompatibleBackend
from pel_core.settings import Settings
from pel_core.vector import QdrantStore

OUTSIDE = (
    "https://api.example.com",
    "http://10.0.0.5:8000",
    "http://localhost:8000",  # a name can be re-pointed; only the literal address is accepted
    "http://127.0.0.1.example.com:8000",
    "http://[::ffff:127.0.0.1]:8000",
)


def test_strict_local_false_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PEL_STRICT_LOCAL", "false")
    with pytest.raises(ValidationError, match="PEL_STRICT_LOCAL=false is not supported"):
        Settings()


def test_strict_local_is_on_by_default() -> None:
    assert Settings().strict_local is True


@pytest.mark.parametrize("url", OUTSIDE)
def test_model_clients_refuse_non_loopback(url: str) -> None:
    lock: dict[str, Any] = {}
    with pytest.raises(ValueError, match="loopback"):
        OllamaAdapter(base_url=url, lock=lock)
    with pytest.raises(ValueError, match="loopback"):
        VllmAdapter(base_url=url)
    with pytest.raises(ValueError, match="loopback"):
        ComfyUIAdapter(base_url=url)
    with pytest.raises(ValueError, match="loopback"):
        QdrantStore(api_key="k", base_url=url)  # pragma: allowlist secret
    with pytest.raises(ValueError, match=r"127\.0\.0\.1"):
        OpenAICompatibleBackend(base_url=f"{url}/v1", served_model="m")


@pytest.mark.parametrize("endpoint", [*OUTSIDE, "http://127.0.0.1:17670"])
def test_openshell_gateway_is_loopback_tls_only(endpoint: str) -> None:
    with pytest.raises(ValueError, match="loopback"):
        OpenShellConfig(binary=Path("/x"), cli_config_home=Path("/x"), policy=Path("/x"),
                        endpoint=endpoint)  # fmt: skip


def test_openshell_default_endpoint_is_accepted() -> None:
    assert OpenShellConfig.default(Path("/repo")).endpoint == "https://127.0.0.1:17670"
