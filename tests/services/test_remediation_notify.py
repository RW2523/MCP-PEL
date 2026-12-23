"""Remediation S2: a workflow's notify step is authorized by Cedar when it sends, like a direct
``send_agent_notification`` call. An approval alone is not enough: with the notification permit
withdrawn from policy, nothing reaches Telegram, even under a standing approval (ADR-0027)."""

from __future__ import annotations

import shutil
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from sqlalchemy import Engine

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import decide_approval
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_e5b_egress import FakeOllama, Internet, finish, owner_files, run
from tests.services.test_p5_vision import LOCK

pytestmark = pytest.mark.services


def without_notifications(source: Path, target: Path) -> Path:
    """A copy of the policies with the notification permit taken out of egress_tools_v1."""
    shutil.copytree(source, target)
    policy = target / "egress_tools_v1.toml"
    text = policy.read_text()
    old = '"propose_meeting_times", "send_agent_notification"]'
    assert old in text
    policy.write_text(text.replace(old, '"propose_meeting_times"]'))
    return target


@pytest.fixture
def live_denied(real_settings: Settings, tmp_path: Path) -> Iterator[tuple[LiveReal, Internet]]:
    internet = Internet()
    egress, token = owner_files(tmp_path)
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(FakeOllama()), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    settings = real_settings.model_copy(update={
        "enable_egress": True, "owner_egress": egress, "telegram_token_file": token,
        "policy_dir": without_notifications(real_settings.policy_dir, tmp_path / "policies"),
    })  # fmt: skip
    gateway = build_real_gateway(settings, adapters={"ollama": adapter},
                                 egress_network=(internet.resolve, internet.fetch))  # fmt: skip
    for live in serve(gateway, real_settings):
        yield live, internet


def test_a_workflow_cannot_notify_once_policy_withdraws_notifications(
    live_denied: tuple[LiveReal, Internet], tokens: Tokens, migrator: Engine
) -> None:
    live, internet = live_denied
    token = tokens.password("pel-test-runner", "analyst-a")
    inputs = {"focus": f"AI hardware {time.monotonic_ns()}"}
    first = run(live, token, "news_digest_v1", inputs)
    assert first["code"] == "APPROVAL_REQUIRED", first  # the workflow itself is still allowed
    assert decide_approval(migrator, first["review_id"], "approved", "owner.test")
    body = finish(live, token, run(live, token, "news_digest_v1", inputs))
    assert body["state"] == "failed", body
    assert internet.sent == []  # nothing reached Telegram
    assert "telegram" not in internet.requests
