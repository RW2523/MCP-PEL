"""The one exception type that crosses module boundaries on a denied or failed request."""

from __future__ import annotations

from pel_core.schemas import ErrorCode, ReasonCode, SafeError


class PelError(Exception):
    """A request ended without a release.

    Carries a caller-safe code and an internal reason for the audit log. It has
    no message parameter on purpose: there is nowhere to put private data.
    """

    def __init__(
        self, code: ErrorCode, reason: ReasonCode, *, review_id: str | None = None
    ) -> None:
        super().__init__(code.value)
        self.code = code
        self.reason = reason
        self.review_id = review_id if code is ErrorCode.APPROVAL_REQUIRED else None
        """Only an approval request id, and only with APPROVAL_REQUIRED (P6.3)."""

    def to_safe_error(self) -> SafeError:
        return SafeError(code=self.code, review_id=self.review_id)
