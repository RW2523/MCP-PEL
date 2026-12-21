"""Blocking work stays off the event loop (stabilization R23).

The viewer is mounted inside the MCP gateway, so a viewer request that waited on the database,
Keycloak or a file inside an async handler stalled every MCP call on that loop. Identity, policy,
audit and handler bodies now run in worker threads.
"""

from __future__ import annotations

import inspect
import time
from typing import Any

import anyio

from pel_core.console.app import Console
from pel_core.viewer.app import Viewer
from pel_core.web.signin import SignIn


def test_a_slow_identity_lookup_does_not_freeze_the_loop() -> None:
    sign_in: Any = object.__new__(SignIn)
    sign_in.identify = lambda request: time.sleep(0.4)  # a slow database or Keycloak call

    async def handler(request: Any, ctx: Any) -> Any:
        raise AssertionError("never reached: nobody is signed in")

    endpoint = sign_in.guarded(lambda ctx: True, lambda ctx, why: None)(handler)
    ticks = 0

    async def main() -> int:
        nonlocal ticks
        async with anyio.create_task_group() as group:

            async def tick() -> None:
                nonlocal ticks
                while True:
                    await anyio.sleep(0.02)
                    ticks += 1

            group.start_soon(tick)
            response = await endpoint(object())
            group.cancel_scope.cancel()
        return int(response.status_code)

    assert anyio.run(main) == 401
    assert ticks >= 8  # the loop kept running while the lookup waited (0 before the fix)


def test_handlers_that_touch_the_database_or_files_are_not_coroutines() -> None:
    for owner, names in (
        (Console, ("session", "status", "jobs", "approvals", "audit_view", "_decide")),
        (Viewer, ("session", "list_artifacts", "content")),
        (SignIn, ("login", "callback", "logout")),
    ):
        for name in names:
            assert not inspect.iscoroutinefunction(getattr(owner, name)), f"{owner.__name__}.{name}"
