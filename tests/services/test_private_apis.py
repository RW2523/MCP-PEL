"""Private applications over HTTP (ADR-0052): real tokens, Cedar, PostgreSQL, approvals and the real
confined step, against a made-up application on 127.0.0.1."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.cli import decide_approval
from pel_core.gateway.app import StartupError, build_real_gateway
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.scope import user_scopes_available
from pel_core.settings import Settings
from tests.apitools import FIXTURES, KEY, Shop, key_folder, running_shop
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_documents import finish

pytestmark = [
    pytest.mark.services,
    pytest.mark.skipif(not user_scopes_available(), reason="needs systemd user scopes"),
]


@pytest.fixture
def shop() -> Iterator[Shop]:
    with running_shop() as running:
        yield running


@pytest.fixture
def live(real_settings: Settings, tmp_path: Path) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(
        update={"enable_private_apis": True, "private_api_dir": FIXTURES}
    )
    # The shop's made-up key, not the real folder.
    gateway = replace(build_real_gateway(settings), secrets_dir=key_folder(tmp_path))
    yield from serve(gateway, real_settings)


def ask(live: LiveReal, token: str, action: str, **parameters: Any) -> dict[str, Any]:
    body = live.call(token, "invoke_private_api", {
        "api": "synthetic-shop", "action": action,
        "parameters_json": json.dumps(parameters)})["structuredContent"]  # fmt: skip
    return dict(body) if "code" in body else finish(live, token, body)


def test_a_read_answers_with_the_reviewed_fields_only(
    live: LiveReal, tokens: Tokens, shop: Shop
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    listed = live.call(token, "list_private_apis", {})["structuredContent"]["apis"]
    assert [a["api"] for a in listed] == ["synthetic-shop"]
    assert {a["action"]: a["needs_approval"] for a in listed[0]["actions"]} == {
        "get_order": False, "list_orders": False, "create_order": True}  # fmt: skip
    assert "18990" not in json.dumps(listed)  # neither the address nor the key's name
    assert "private_api_" not in json.dumps(listed)
    done = ask(live, token, "get_order", reference="A-7", detail=True)
    assert done["state"] == "succeeded", done
    assert done["result"] == {
        "api": "synthetic-shop", "action": "get_order", "status": 200, "label": "L2",
        "data": {"reference": "A-7", "total": 12.5, "lines": [{"article": "cup"}]},
        "fields_left_out": True,
    }  # fmt: skip
    assert shop.seen == [("GET", "/v1/orders/A-7?detail=true", None, KEY)]
    again = ask(live, token, "list_orders", city="Rome")
    assert again["result"]["data"] == {"items": [{"reference": "A-1"}]}


@pytest.mark.parametrize(
    ("reference", "code"),
    [("missing", "api_refused"), ("moved", "api_failed"), ("page", "api_answer_not_json"),
     ("huge", "api_answer_too_large"), ("wrong", "api_answer_unexpected"),
     ("keyback", "api_answer_unexpected")],
)  # fmt: skip
def test_a_bad_answer_is_a_code_and_nothing_of_it(
    live: LiveReal, tokens: Tokens, shop: Shop, reference: str, code: str
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    done = ask(live, token, "get_order", reference=reference)
    assert (done["state"], done["error_code"], done.get("result")) == ("failed", code, None)
    assert len(shop.seen) == 1  # asked once, and a redirect was not followed


def test_a_change_waits_for_an_approval_of_exactly_that_call(
    live: LiveReal, tokens: Tokens, shop: Shop, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    article = f"cup-{id(shop)}"
    asked = ask(live, token, "create_order", article=article, amount=2.5)
    assert asked["code"] == "APPROVAL_REQUIRED"
    assert shop.seen == []
    with migrator.connect() as db:
        scope = db.execute(text("SELECT scope FROM pel.approvals WHERE id = :i"),
                           {"i": asked["review_id"]}).scalar_one()  # fmt: skip
    assert (scope["api"], scope["call"], scope["method"]) == (
        "synthetic-shop", "create_order", "POST")  # fmt: skip
    assert json.loads(scope["parameters"]) == {"article": article, "amount": 2.5}
    assert KEY not in json.dumps(scope)
    assert decide_approval(migrator, asked["review_id"], "approved", "tests")
    other = ask(live, token, "create_order", article=article, amount=3)
    assert other["code"] == "APPROVAL_REQUIRED"  # another amount is another call
    assert shop.created == 0
    done = ask(live, token, "create_order", amount=2.5, article=article)
    assert done["result"]["data"] == {"reference": "A-2"}
    assert done["result"]["fields_left_out"] is True
    assert shop.created == 1
    again = ask(live, token, "create_order", article=article, amount=2.5)
    assert again["code"] == "APPROVAL_REQUIRED"  # one approval, one call
    assert shop.created == 1


def test_a_lost_answer_to_a_change_says_the_outcome_is_unknown(
    live: LiveReal, tokens: Tokens, shop: Shop, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    asked = ask(live, token, "create_order", article="slow")
    assert decide_approval(migrator, asked["review_id"], "approved", "tests")
    done = ask(live, token, "create_order", article="slow")
    assert (done["state"], done["error_code"]) == ("failed", "api_unknown_outcome")
    assert shop.created == 1  # never sent twice


def test_other_people_and_wrong_calls_are_refused(
    live: LiveReal, tokens: Tokens, shop: Shop
) -> None:
    employee = tokens.password("pel-test-runner", "employee-a")
    assert live.call(employee, "list_private_apis", {})["structuredContent"] == {"apis": []}
    assert ask(live, employee, "get_order", reference="A-1")["code"] == "POLICY_DENIED"
    agent = live.call(tokens.agent(), "invoke_private_api",
                      {"api": "synthetic-shop", "action": "get_order"})  # fmt: skip
    assert agent["structuredContent"]["code"] == "POLICY_DENIED"
    analyst = tokens.password("pel-test-runner", "analyst-a")
    assert ask(live, analyst, "delete_everything")["code"] == "POLICY_DENIED"
    for wrong in ({}, {"reference": ".."}, {"reference": "A", "url": "http://x"}):
        assert ask(live, analyst, "get_order", **wrong)["code"] == "INVALID_SCHEMA", wrong
    refused = live.call(analyst, "invoke_private_api", {
        "api": "synthetic-shop", "action": "get_order", "base_url": "http://127.0.0.1:1"})  # fmt: skip
    assert refused["structuredContent"]["code"] == "INVALID_SCHEMA"
    assert shop.seen == []


def test_an_application_that_is_not_running_is_a_clear_code(live: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    done = ask(live, token, "get_order", reference="A-1")
    assert (done["state"], done["error_code"]) == ("failed", "api_unreachable")


def test_a_wrong_file_refuses_the_start(real_settings: Settings, tmp_path: Path) -> None:
    shutil.copy(FIXTURES / "synthetic-shop.toml", tmp_path / "other-name.toml")
    settings = real_settings.model_copy(
        update={"enable_private_apis": True, "private_api_dir": tmp_path}
    )
    with pytest.raises(StartupError, match="private APIs"):
        build_real_gateway(settings)


def test_the_step_reaches_its_one_port_and_no_other(tmp_path: Path, shop: Shop) -> None:
    """The step is given the shop's port, and asked with a path that names another address."""

    def step(port: int, path: str) -> dict[str, Any]:
        return run_confined(
            ["pel_core.sandbox.api_step", "--port", str(port)],
            {"method": "GET", "path": path, "body": None, "headers": {"X-Shop-Key": KEY},
             "timeout": 2},
            work_root=tmp_path, memory_mib=512, cpu_seconds=20, max_tasks=16, cgroup=True,
            timeout_seconds=20, should_cancel=lambda: False,
        )  # fmt: skip

    assert step(18990, "/v1/orders/A-1")["status"] == 200
    for path in ("http://127.0.0.1:54329/", "v1", "//127.0.0.1:54329/x"):
        with pytest.raises(SandboxFailed):
            step(18990, path)
    assert all(port_path[1].startswith("/v1") for port_path in shop.seen)
