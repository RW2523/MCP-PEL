"""Private applications, offline (ADR-0052): what a reviewed file may say, how a call is built,
and what the ``invoke_private_api`` job keeps of an answer. The step runs in the services tests."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.apitools import FIXTURES, KEY, key_folder
from tests.unit.test_e4_live_vision import Owners, session_job
from tests.unit.test_workflow_engine import GRANT

import pel_core.jobs  # noqa: F401 - the runner needs the jobs package first
from pel_core.jobs.worker import HandlerFailed
from pel_core.private_api import call as call_module
from pel_core.private_api.call import InvokePrivateApi, read_parameters
from pel_core.private_api.config import (
    RESERVED_PORTS,
    Credential,
    PrivateApi,
    PrivateApiError,
    load_api,
    load_apis,
    only_declared,
)
from pel_core.sandbox.adapter_executor import APPS
from pel_core.sandbox.runner import SandboxFailed
from pel_core.settings import Settings

FILE = FIXTURES / "synthetic-shop.toml"


@pytest.fixture
def shop() -> PrivateApi:
    return load_api(FILE)


def changed(folder: Path, old: str, new: str) -> Path:
    text = FILE.read_text()
    assert old in text, old
    path = folder / FILE.name
    path.write_text(text.replace(old, new, 1))
    return path


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("http://127.0.0.1:18990", "http://10.0.0.40:18990"),
        ("http://127.0.0.1:18990", "https://api.example.com"),
        ("http://127.0.0.1:18990", "http://127.0.0.1:18990/admin"),
        ("http://127.0.0.1:18990", "http://127.0.0.1:11434"),  # a model server
        ("http://127.0.0.1:18990", "http://127.0.0.1:54329"),  # MCP-PEL's database
        ('label = "L2"', 'label = "L3"'),
        ("private_api_synthetic_shop", "postgres_password"),  # another secret
        ("private_api_synthetic_shop", "../private_api_x"),
        ('header = "X-Shop-Key"', 'header = "Host"'),
        ('method = "POST"\npath = "/v1/orders"\neffect = "write"',
         'method = "POST"\npath = "/v1/orders"\neffect = "read"'),
        ('path = "/v1/orders/{reference}"', 'path = "/v1/orders/{other}"'),
        ('path = "/v1/orders/{reference}"', 'path = "/v1/../admin/{reference}"'),
        ('path = "/v1/orders/{reference}"', 'path = "/v1/orders/{reference}?all=1"'),
        ('"maxLength":40', '"maxLength":40,"pattern":"^(a+)+$"'),  # outside the small subset
        ('"minLength":1,"maxLength":40', '"minLength":1'),
        ('{"type":"boolean"}', '{"type":"array","items":{"type":"string"}}'),
        ('id = "list_orders"', 'id = "get_order"'),
        ('roles = ["financial_analyst"]', 'roles = ["external_agent"]'),
        ("version = 1", 'version = 1\napprove = "never"'),
    ],
)  # fmt: skip
def test_a_file_that_says_too_much_is_refused(tmp_path: Path, old: str, new: str) -> None:
    with pytest.raises(PrivateApiError):
        load_api(changed(tmp_path, old, new))


def test_no_file_can_name_a_port_of_this_gateway(tmp_path: Path) -> None:
    for port, _ in APPS.values():
        assert port in RESERVED_PORTS
    settings = Settings.model_construct()
    assert {settings.port, settings.console_port, settings.db_port,
            settings.qdrant_port} <= RESERVED_PORTS  # fmt: skip
    with pytest.raises(PrivateApiError, match="a port of MCP-PEL"):
        load_apis(FIXTURES, frozenset({18990}))


def test_nothing_is_registered_by_default() -> None:
    assert load_apis() == {}
    assert Settings.model_construct().enable_private_apis is False


def test_a_value_can_only_fill_its_own_place(shop: PrivateApi) -> None:
    get = shop.action("get_order")
    assert get is not None
    path, body = get.target({"reference": "../../admin?x=1&y=/ü", "detail": True})
    assert path == "/v1/orders/..%2F..%2Fadmin%3Fx%3D1%26y%3D%2F%C3%BC?detail=true"
    assert body is None
    for dots in ("..", ".", "a\r\nHost: x"):
        with pytest.raises(PrivateApiError):
            get.target({"reference": dots})
    listed = shop.action("list_orders")
    assert listed is not None
    assert listed.target({"city": "a&b=c d"})[0] == "/v1/orders?city=a%26b%3Dc%20d"
    make = shop.action("create_order")
    assert make is not None
    assert make.target({"article": "cup"}) == ("/v1/orders", {"article": "cup"})


def test_parameters_follow_the_reviewed_schema(shop: PrivateApi) -> None:
    assert read_parameters(shop, "get_order", '{"reference":"A-1"}') == {"reference": "A-1"}
    for wrong in ("{}", "[]", "x", '{"reference":1}', '{"reference":"A","admin":true}',
                  '{"reference":"A","reference":"B"}',
                  '{"reference":"' + "a" * 41 + '"}'):  # fmt: skip
        assert read_parameters(shop, "get_order", wrong) is None, wrong
    assert read_parameters(shop, "drop_everything", "{}") is None


def test_only_named_fields_are_kept_at_every_depth(shop: PrivateApi) -> None:
    get = shop.action("get_order")
    assert get is not None
    answer = {"reference": "A-1", "customer_email": "x", "lines": [{"article": "cup", "cost": 3}]}
    assert only_declared(get.output_schema, answer) == (
        {"reference": "A-1", "lines": [{"article": "cup"}]}, True)  # fmt: skip
    assert only_declared(get.output_schema, {"reference": "A"}) == ({"reference": "A"}, False)


def test_a_key_is_one_plain_line() -> None:
    credential = Credential(file="private_api_x", header="Authorization", scheme="Bearer")
    assert credential.headers("a" * 20) == {"Authorization": "Bearer " + "a" * 20}
    for bad in ("short", "two words here", "line\nX-Admin: 1"):
        with pytest.raises(PrivateApiError):
            credential.headers(bad)


# --- the job --------------------------------------------------------------------------------------


class Approvals:
    def __init__(self, good: bool = True) -> None:
        self.good = good
        self.used: list[str] = []

    def consume(self, approval: str, ctx: Any, digest: str, job_id: str) -> bool:
        self.used.append(digest)
        return self.good


def run(
    folder: Path, answer: Any, action: str = "get_order",
    parameters: str = '{"reference":"A-1"}', **parts: Any,
) -> tuple[Any, list[dict[str, Any]]]:  # fmt: skip
    api = load_api(FILE)
    sent: list[dict[str, Any]] = []

    def step(command: list[str], message: dict[str, Any], **limits: Any) -> dict[str, Any]:
        assert command == ["pel_core.sandbox.api_step", "--port", "18990"]
        assert KEY not in " ".join(command)
        sent.append({**message, "stoppable": limits["should_cancel"]()})
        if isinstance(answer, Exception):
            raise answer
        return {"status": 200, "body": answer}

    job = session_job()
    object.__setattr__(job, "request", {
        "api": api.id, "action": action, "parameters_json": parameters,
        "api_digest": parts.pop("digest", api.digest), "approval_id": "apr-1"})  # fmt: skip
    handler = InvokePrivateApi(
        apis={api.id: api}, owners=parts.pop("owners", Owners()),
        approvals=parts.pop("approvals", Approvals()),
        permits=parts.pop("permits", lambda *_: True),
        secrets_dir=parts.pop("secrets", None) or key_folder(folder), work_root=folder / "w",
        runner=step,
    )  # fmt: skip
    return handler(job, parts.pop("stop", lambda: False), GRANT), sent


@pytest.fixture(autouse=True)
def _scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(call_module, "user_scopes_available", lambda: True)


def test_an_answer_shows_only_reviewed_fields(tmp_path: Path) -> None:
    found, sent = run(tmp_path, {"reference": "A-1", "customer_email": "jane@example.test"})
    assert found == {"api": "synthetic-shop", "action": "get_order", "status": 200,
                     "data": {"reference": "A-1"}, "fields_left_out": True,
                     "label": "L2"}  # fmt: skip
    assert sent[0]["headers"] == {"X-Shop-Key": KEY}
    listed, _ = run(tmp_path, [{"reference": "A-1", "customer": "x"}], "list_orders",
                    '{"city":"Rome"}')  # fmt: skip
    assert listed["data"] == {"items": [{"reference": "A-1"}]}


@pytest.mark.parametrize("answer", [{"reference": 7}, {}, {"reference": KEY},
                                    {"reference": "a\x00b"}, {"reference": "\ud800"}])  # fmt: skip
def test_an_unexpected_answer_is_not_shown(tmp_path: Path, answer: Any) -> None:
    with pytest.raises(HandlerFailed, match="api_answer_unexpected"):
        run(tmp_path, answer)


def test_a_write_uses_one_approval_and_never_guesses_its_outcome(tmp_path: Path) -> None:
    order = '{"article":"cup"}'
    approvals = Approvals()
    made, _ = run(tmp_path, {"reference": "A-2"}, "create_order", order, approvals=approvals)
    assert made["data"] == {"reference": "A-2"}
    assert len(approvals.used) == 1
    odd, _ = run(tmp_path, {"unexpected": 1}, "create_order", order)
    assert (odd["data"], odd["fields_left_out"]) == (None, True)  # it happened: not a failure
    for lost in ("timeout", "api_unknown_outcome", "api_answer_not_json", "bad_output"):
        with pytest.raises(HandlerFailed, match="api_unknown_outcome"):
            run(tmp_path, SandboxFailed(lost), "create_order", order)
    with pytest.raises(HandlerFailed, match="api_unreachable"):  # certain: nothing was sent
        run(tmp_path, SandboxFailed("api_unreachable"), "create_order", order)
    with pytest.raises(HandlerFailed, match="approval_invalid"):
        run(tmp_path, {"reference": "A-3"}, "create_order", order, approvals=Approvals(False))


def test_a_changed_file_a_lost_right_or_a_missing_key_stops_the_call(tmp_path: Path) -> None:
    good = {"reference": "A-1"}
    with pytest.raises(HandlerFailed, match="api_changed"):
        run(tmp_path, good, digest="0" * 64)
    with pytest.raises(HandlerFailed, match="not_authorized"):
        run(tmp_path, good, permits=lambda *_: False)
    with pytest.raises(HandlerFailed, match="not_authorized"):  # revoked during the call
        run(tmp_path, good, owners=Owners(fail_after=1))
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(HandlerFailed, match="credential_unavailable"):
        run(tmp_path, good, secrets=empty)
    open_key = tmp_path / "open"
    open_key.mkdir()
    (key_folder(open_key) / "private_api_synthetic_shop").chmod(0o644)
    with pytest.raises(HandlerFailed, match="credential_unavailable"):
        run(tmp_path, good, secrets=open_key)
    assert timedelta(seconds=load_api(FILE).timeout_seconds + 15) < timedelta(seconds=300)
