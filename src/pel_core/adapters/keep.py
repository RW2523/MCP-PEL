"""Keep the main text model loaded (ADR-0061, owner decision 2027-01-01).

The first answer after a quiet time waited about 100 seconds for Qwen4 to load. With
``PEL_KEEP_TEXT_MODEL_LOADED`` the gateway loads it at start and again whenever it is gone. It asks
like any other user of the application (a lease from the one lifecycle manager) and always gives
way: it never stops another application to make room, and it does nothing during an emergency stop,
while the Spark is hot, or after an operator unloaded the application, until a job uses it again.
No person's data is involved: loading sends the model's name and one fixed made-up text.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from pel_core.adapters.lifecycle import LifecycleManager, NotReady

_logger = logging.getLogger("pel.keep")
HOLDER = "keep-loaded"
CHECK_SECONDS = 15.0


class KeepLoaded:
    def __init__(
        self,
        lifecycle: LifecycleManager,
        app_id: str,
        model: str,
        *,
        admits: Callable[[], bool] = lambda: True,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lifecycle = lifecycle
        self._app_id = app_id
        self._model = model
        self._admits = admits
        self._monotonic = monotonic
        self._next = 0.0
        self._said: str | None = None
        lifecycle.keep(app_id)

    def __call__(self) -> bool:
        """Called every second by the gateway; True when it loaded the model."""
        if self._monotonic() < self._next:
            return False
        try:
            return self._check()
        finally:
            self._next = self._monotonic() + CHECK_SECONDS

    def _check(self) -> bool:
        if self._lifecycle.unloaded_by_operator(self._app_id):
            return self._waits("an operator unloaded it")
        if not self._admits():
            return self._waits("the Spark is hot")
        try:
            lease = self._lifecycle.ensure_ready(self._app_id, HOLDER, evict=False)
        except NotReady as waiting:
            return self._waits(waiting.reason)
        try:
            # The gateway's own control call, like the health check: not a job step.
            loaded = bool(self._lifecycle.adapter(self._app_id).preload(self._model))  # type: ignore[attr-defined]
        finally:
            self._lifecycle.release(lease)
        self._said = None
        if loaded:
            _logger.info("%s is loaded and stays loaded", self._model)
        return loaded

    def _waits(self, why: str) -> bool:
        if why != self._said:  # once per reason, not every 15 seconds
            self._said = why
            _logger.info("%s is not kept loaded now: %s", self._model, why)
        return False
