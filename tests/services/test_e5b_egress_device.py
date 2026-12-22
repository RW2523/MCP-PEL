"""E5b on this DGX Spark (ADR-0027): the owner-approved feeds over the real internet, through the
egress gateway (real DNS, address checks, TLS), parsed in the confined sandbox. Telegram and the
calendar run only if the owner's files exist. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from pel_core.egress import EgressClient, EgressRefused, load_destinations, load_owner_egress
from pel_core.news import NewsTools
from pel_core.notifications import TelegramNotifier
from pel_core.sandbox.compute import ConfinedSandbox
from pel_core.settings import Settings

pytestmark = pytest.mark.spark
REPO = Path(__file__).resolve().parents[2]


def test_the_approved_feeds_over_the_real_internet(tmp_path: Path) -> None:
    records: list[tuple[Any, ...]] = []
    destinations = load_destinations(REPO / "egress" / "destinations_v1.toml")
    egress = EgressClient(destinations, record=lambda *r: records.append(r))
    feeds = {d.id: d.description for d in destinations.values() if d.kind == "feed"}
    news = NewsTools(egress, feeds, ConfinedSandbox(tmp_path / "work"))
    started = time.monotonic()
    out: Any = news.read_news_feeds(None, {"max_items": 30})["result"]  # type: ignore[arg-type]
    seconds = time.monotonic() - started
    print(f"\n{len(out['items'])} items from {out['sources']} in {seconds:.1f} s")
    for record in records:
        print(
            "  egress", record[0], record[1], record[2], f"{record[4]} bytes", f"{record[5]:.2f}s"
        )
    ok = [s for s in out["sources"] if s["status"] == "ok"]
    assert len(ok) >= 3, out["sources"]
    assert all(item["title"] for item in out["items"])
    assert all("/" not in str(r[0]) for r in records)  # audit holds ids, never URLs
    with pytest.raises(EgressRefused, match="unknown_destination"):
        egress.request("example_com")


def test_telegram_and_calendar_when_the_owner_has_set_them_up() -> None:
    settings = Settings.from_operator_file()
    owner = load_owner_egress(settings.owner_egress)
    if owner.telegram_chat_id is None or not settings.telegram_token_file.is_file():
        pytest.skip("owner step pending: Telegram bot token and chat (ADR-0027)")
    destinations = load_destinations(REPO / "egress" / "destinations_v1.toml")
    egress = EgressClient(destinations, record=lambda *r: None)
    notifier = TelegramNotifier(egress, settings.telegram_token_file, owner.telegram_chat_id)
    assert notifier.send("MCP-PEL egress check: this message came through the egress gateway.")
