"""AP3 (ADR-0045): the event feed's cursor never skips a change made within the same second as
the last one returned (the person's lists give times to the second), never repeats one, and the
notification text is the workspace's one fixed notice."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from starlette.requests import Request

from pel_core.api.app import FINISHED_NOTICE, ApplicationApi
from pel_core.errors import PelError
from pel_core.schemas import ErrorCode, ReasonCode

REPO = Path(__file__).resolve().parents[2]


class Lists:
    def __init__(self) -> None:
        self.jobs: list[dict[str, Any]] = []

    def visible_capabilities(self, ctx: Any) -> tuple[()]:
        return ()

    def call(self, ctx: Any, name: object, arguments: Any) -> dict[str, Any]:
        if name == "list_my_jobs":
            return {"jobs": list(self.jobs)}
        raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.OUTSIDE_CLIENT_SCOPE)


def job(state: str, at: str) -> dict[str, Any]:
    return {"job_id": "job-" + "a" * 32, "tool": "submit_mock_task", "state": state,
            "created_at": "2026-12-27T10:00:00Z", "updated_at": at, "attempts": 0,
            "error_code": None}  # fmt: skip


def page(api: ApplicationApi, after: str = "") -> dict[str, Any]:
    query = f"after={after}".encode() if after else b""
    request = Request({"type": "http", "method": "GET", "path": "/", "query_string": query,
                       "headers": []})  # fmt: skip
    return dict(json.loads(bytes(api.events(request, None).body)))  # type: ignore[arg-type]


def test_a_change_within_the_same_second_is_neither_skipped_nor_repeated() -> None:
    lists = Lists()
    api = ApplicationApi(verifier=None, resolver=None, service=lists)  # type: ignore[arg-type]
    lists.jobs = [job("running", "2026-12-27T10:00:05Z")]
    first = page(api)
    assert [e["state"] for e in first["items"]] == ["running"]
    lists.jobs = [job("succeeded", "2026-12-27T10:00:05Z")]  # the same second
    second = page(api, first["next"])
    assert [e["state"] for e in second["items"]] == ["succeeded"]
    assert page(api, second["next"])["items"] == []  # and never again
    lists.jobs = [job("succeeded", "2026-12-27T10:00:05Z")]
    assert page(api, second["next"])["next"] == second["next"]


def test_the_notification_text_is_the_workspaces_fixed_notice() -> None:
    page_source = (REPO / "console/src/workspace/main.tsx").read_text()
    found = re.search(r'const FINISHED_NOTICE = "([^"]+)"', page_source)
    assert found is not None
    assert found.group(1) == FINISHED_NOTICE
