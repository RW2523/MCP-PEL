"""An answer shown while it is written (ADR-0063), through the real gateway and database: its owner
sees the words grow, nobody else does, a revoked grant takes them away at once, every text is
audited once, and nothing of it is stored before the job ends. The model is scripted."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.cli import revoke_grant
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, new_grant, serve
from tests.services.test_p4_generate_text import LOCK, FakeOllama, _uncached
from tests.services.test_p8_console import audit_count
from tests.services.test_w1_workspace import Person
from tests.services.test_w2_conversations import conversation, ok, send, settle

pytestmark = pytest.mark.services
MARK = f"BOAT-{secrets.token_hex(6)}"  # found in no row of an earlier run
WORDS = (f"Synthetic {MARK} ", "paper ", "boat.")


class Writer(FakeOllama):
    """Writes one piece, waits for ``more``, then writes the rest."""

    def __init__(self) -> None:
        super().__init__()
        self.more = threading.Event()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path != "/api/chat":
            return super().__call__(request)

        def lines() -> Iterator[bytes]:
            for n, word in enumerate(WORDS):
                yield json.dumps({"message": {"content": word}, "done": False}).encode() + b"\n"
                if n == 0:
                    self.more.wait(20)
            yield json.dumps({"message": {"content": ""}, "done": True, "eval_count": 3}).encode()

        return httpx2.Response(200, content=lines())


@pytest.fixture
def writer() -> Iterator[Writer]:
    made = Writer()
    yield made
    made.more.set()


def started(settings: Settings, writer: Writer, *, on: bool) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(writer), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    wanted = _uncached(settings).model_copy(
        update={"enable_workspace": True, "stream_text_answers": on}
    )
    running = serve(build_real_gateway(wanted, adapters={"ollama": adapter}), settings)
    yield next(running)
    writer.more.set()  # let a job that still writes end before the gateway closes
    running.close()


@pytest.fixture
def live(real_settings: Settings, writer: Writer) -> Iterator[LiveReal]:
    yield from started(real_settings, writer, on=True)


@pytest.fixture
def quiet(real_settings: Settings, writer: Writer) -> Iterator[LiveReal]:
    yield from started(real_settings, writer, on=False)


def until_written(person: Person, mid: str) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while True:
        shown = dict(ok(person.get(f"/api/v1/answers/{mid}")))
        if "partial" in shown:
            return shown
        assert time.monotonic() < deadline, shown
        time.sleep(0.05)


def test_the_owner_sees_the_words_grow_and_nobody_else_does(
    live: LiveReal, identities: dict[str, Any], writer: Writer, migrator: Engine,
    app_engine: Engine,
) -> None:  # fmt: skip
    new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    before = audit_count(app_engine, "user-analyst-a", "get_job_result", "allowed")
    mid = send(person, conversation(person), "Synthetic: a boat please", "text")["answer"]["id"]
    for _ in range(3):
        shown = until_written(person, mid)
        assert (shown["state"], shown["partial"]) == ("running", WORDS[0])
        assert "result" not in shown
    # one record for this text, however often the page asks
    assert audit_count(app_engine, "user-analyst-a", "get_job_result", "allowed") == before + 1

    stranger = Person(live, identities, "employee-a")
    assert stranger.get(f"/api/v1/answers/{mid}").status_code == 404
    with app_engine.connect() as db:  # the unfinished text is in no table a job or chat uses
        for table in ("jobs", "workspace_messages"):
            found = db.execute(text(
                f"SELECT count(*) FROM pel.{table} t WHERE t::text LIKE :m"  # noqa: S608
            ), {"m": f"%{MARK}%"}).scalar_one()  # fmt: skip
            assert found == 0, table

    writer.more.set()
    done = settle(person, mid)
    assert done["result"]["text"] == "".join(WORDS)
    assert "partial" not in done


def test_a_revoked_grant_takes_the_words_away_while_they_are_written(
    live: LiveReal, identities: dict[str, Any], writer: Writer, migrator: Engine,
) -> None:  # fmt: skip
    grant = new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    mid = send(person, conversation(person), "Synthetic: another boat", "text")["answer"]["id"]
    until_written(person, mid)
    revoke_grant(migrator, grant)
    try:
        for reader in (person, Person(live, identities, "analyst-a")):  # the open page, a new one
            shown = reader.get(f"/api/v1/answers/{mid}")
            body = shown.json()
            assert "partial" not in body
            assert "result" not in body
            assert shown.status_code == 401 or body["state"] in {"unavailable", "failed"}, body
    finally:
        new_grant(migrator, "user-analyst-a")


def test_switched_off_the_answer_comes_whole(
    quiet: LiveReal, identities: dict[str, Any], writer: Writer, migrator: Engine,
) -> None:  # fmt: skip
    new_grant(migrator, "user-analyst-a")
    person = Person(quiet, identities, "analyst-a")
    mid = send(person, conversation(person), "Synthetic: a last boat", "text")["answer"]["id"]
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        assert "partial" not in ok(person.get(f"/api/v1/answers/{mid}"))
        time.sleep(0.1)
    writer.more.set()
    assert settle(person, mid)["result"]["text"] == "".join(WORDS)
