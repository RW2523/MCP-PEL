"""The console starts or refuses cleanly, like the gateway (stabilization R25).

Before the fix a start-up problem (issuer unreachable, database down, bad settings) ended the
console with a Python traceback instead of one line and exit status 2.
"""

from __future__ import annotations

from typing import Any

import pytest

from pel_core.console import server
from pel_core.console.server import ConsoleStartupError


def test_a_start_up_error_is_one_line_and_status_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(_: Any) -> Any:
        raise ConsoleStartupError("the issuer publishes no usable signing key")

    monkeypatch.setattr(server, "build_console", refuse)
    assert server.main() == 2
    err = capsys.readouterr().err
    assert err.strip() == "refusing to start: the issuer publishes no usable signing key"
    assert "Traceback" not in err


def test_invalid_settings_are_one_line_and_status_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("PEL_STRICT_LOCAL", "false")
    assert server.main() == 2
    assert capsys.readouterr().err.startswith("invalid settings:")
