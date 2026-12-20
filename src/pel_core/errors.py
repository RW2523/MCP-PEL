"""The one exception type that crosses module boundaries on a denied or failed request."""

from __future__ import annotations

from pel_core.schemas import ErrorCode, ReasonCode, SafeError


class PelError(Exception):
    """A request ended without a release.

    Carries a caller-safe code and an internal reason for the audit log. It has
    no message parameter on purpose: there is nowhere to put private data.
    """

    def __init__(self, code: ErrorCode, reason: ReasonCode) -> None:
        super().__init__(code.value)
        self.code = code
        self.reason = reason

    def to_safe_error(self) -> SafeError:
        return SafeError(code=self.code)
