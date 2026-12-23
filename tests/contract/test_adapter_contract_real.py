"""The shared adapter contract, run on the three reviewed adapters themselves (blueprint goal G02;
final stabilization: before, only the mock adapter ran it offline).

Each real adapter class runs against a stand-in server that is up only between its profile's
``start`` and ``stop`` (a reviewed-profile stand-in script that touches and removes a flag file),
so the contract is the same one the mock adapter meets:

- the manifest is valid and safe; compatibility is reported, never assumed;
- start and stop are idempotent, and health follows them;
- ``execute`` refuses without a grant, refuses an unknown operation, refuses while the application
  is not running (a typed ``AdapterRefused``, never a raw transport error), and returns typed
  output that carries no authority.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from tests.unit.test_comfyui_adapter import FakeComfy
from tests.unit.test_ollama_adapter import LOCK as OLLAMA_LOCK
from tests.unit.test_ollama_adapter import fake as fake_ollama
from tests.unit.test_vllm_adapter import fake as fake_vllm

from pel_core.adapters import AdapterRefused
from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import PROFILE as VLLM_PROFILE
from pel_core.adapters.vllm import VllmAdapter
from pel_core.jobs.grants import SignedGrant

GRANT = SignedGrant(grant_id="xg-test", key_id="ed25519-test", body_canonical="{}", signature="x")


def switchable(inner: httpx2.MockTransport, flag: Path) -> httpx2.MockTransport:
    """The stand-in server answers only while the profile has "started" it."""

    def handler(request: httpx2.Request) -> httpx2.Response:
        if not flag.exists():
            raise httpx2.ConnectError("connection refused", request=request)
        return inner.handle_request(request)

    return httpx2.MockTransport(handler)


def profile(tmp_path: Path, flag: Path) -> Path:
    script = tmp_path / "profile.sh"
    script.write_text(f'#!/bin/sh\ncase "$1" in\n  start) touch "{flag}" ;;\n'
                      f'  stop) rm -f "{flag}" ;;\nesac\n')  # fmt: skip
    script.chmod(0o700)
    return script


def ollama(tmp_path: Path) -> tuple[Any, str, dict[str, Any]]:
    flag = tmp_path / "up"
    adapter = OllamaAdapter(lock=OLLAMA_LOCK, transport=switchable(fake_ollama(), flag),
                            profile=profile(tmp_path, flag), startup_poll=0.0)  # fmt: skip
    return adapter, "ollama.chat", {"model": "qwen4:35b-a3b",
                                    "messages": [{"role": "user", "content": "12*17"}]}  # fmt: skip


def vllm(tmp_path: Path) -> tuple[Any, str, dict[str, Any]]:
    flag = tmp_path / "up"
    weights = tmp_path / "weights"
    weights.mkdir()
    (weights / "config.json").write_text("{}")
    adapter = VllmAdapter(
        transport=switchable(fake_vllm(), flag), profile=profile(tmp_path, flag),
        reviewed_profile=VLLM_PROFILE, weights=weights, startup_poll=0.0,
    )  # fmt: skip
    request = {"messages": [{"role": "user", "content": "plan"}],
               "output_schema": {"type": "object"}, "schema_name": "plan_proposal"}  # fmt: skip
    return adapter, "llm.structured", request


def comfyui(tmp_path: Path) -> tuple[Any, str, dict[str, Any]]:
    flag = tmp_path / "up"
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    adapter = ComfyUIAdapter(
        transport=switchable(httpx2.MockTransport(FakeComfy()), flag),
        profile=profile(tmp_path, flag), checkpoints=checkpoints, poll=0.0,
    )  # fmt: skip
    adapter._checkpoint_verified = lambda: True  # type: ignore[method-assign]  # 2 GB file
    return adapter, "comfyui.txt2img", {"prompt": "a lighthouse"}


REAL: dict[str, Callable[[Path], tuple[Any, str, dict[str, Any]]]] = {
    "ollama": ollama, "vllm-qwen4": vllm, "comfyui": comfyui}  # fmt: skip


@pytest.fixture(params=sorted(REAL))
def case(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[Any, str, dict[str, Any]]:
    return REAL[request.param](tmp_path)


def test_manifest_is_valid_and_safe(case: tuple[Any, str, dict[str, Any]]) -> None:
    adapter, operation, _ = case
    manifest = adapter.manifest()
    assert manifest.platform.architecture == "aarch64"
    assert manifest.security.allow_user_supplied_commands is False
    assert manifest.security.approved_workflows_only is True
    assert operation in {c.operation for c in manifest.capabilities}


def test_start_and_stop_are_idempotent_and_health_follows(
    case: tuple[Any, str, dict[str, Any]],
) -> None:
    adapter, _, _ = case
    assert adapter.check_compatibility().compatible
    assert not adapter.health().healthy
    adapter.start()
    adapter.start()
    assert adapter.health().healthy
    adapter.stop()
    adapter.stop()
    assert not adapter.health().healthy


def test_execute_refuses_without_a_grant_unknown_operations_and_when_stopped(
    case: tuple[Any, str, dict[str, Any]],
) -> None:
    adapter, operation, parameters = case
    with pytest.raises(AdapterRefused):
        adapter.execute(operation, parameters, GRANT)  # not running: typed refusal
    adapter.start()
    with pytest.raises(AdapterRefused):
        adapter.execute(operation, parameters, None)
    with pytest.raises(AdapterRefused):
        adapter.execute("shell.exec", {"cmd": "id"}, GRANT)
    result = adapter.execute(operation, parameters, GRANT)
    assert isinstance(result.output, dict)
    assert result.output
    assert "authorized" not in json.dumps(result.output)
    adapter.stop()
