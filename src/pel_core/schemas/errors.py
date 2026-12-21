"""The error contract: a closed set of codes with fixed messages.

Callers are untrusted, so an error carries a stable code and a fixed sentence.
There is deliberately no free-text field: nothing from a stack trace, backend
response, policy rule or private record can reach a caller through an error.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType

from pydantic import computed_field

from pel_core.schemas._base import Contract, Identifier


class ErrorCode(StrEnum):
    UNAUTHORIZED = "UNAUTHORIZED"
    POLICY_DENIED = "POLICY_DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    NOT_INSTALLED = "NOT_INSTALLED"
    INCOMPATIBLE = "INCOMPATIBLE"
    RESOURCE_QUEUED = "RESOURCE_QUEUED"
    INVALID_SCHEMA = "INVALID_SCHEMA"
    BACKEND_UNHEALTHY = "BACKEND_UNHEALTHY"
    TIMEOUT = "TIMEOUT"
    CANCELED = "CANCELED"
    RELEASE_DENIED = "RELEASE_DENIED"
    RESULT_EXPIRED = "RESULT_EXPIRED"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    """A storage quota is full (E1.3): waiting does not help; deleting artifacts does."""
    INTERNAL_ERROR = "INTERNAL_ERROR"


SAFE_MESSAGES = MappingProxyType(
    {
        ErrorCode.UNAUTHORIZED: "Authentication is required or was not accepted.",
        ErrorCode.POLICY_DENIED: "This request is not permitted.",
        ErrorCode.APPROVAL_REQUIRED: "This request needs approval before it can run.",
        ErrorCode.NOT_INSTALLED: "This capability is not available on this system.",
        ErrorCode.INCOMPATIBLE: "This capability is not supported on this system.",
        ErrorCode.RESOURCE_QUEUED: "The request is waiting for compute resources.",
        ErrorCode.INVALID_SCHEMA: "The request does not match the capability's schema.",
        ErrorCode.BACKEND_UNHEALTHY: "The capability is temporarily unavailable.",
        ErrorCode.TIMEOUT: "The request ran out of time.",
        ErrorCode.CANCELED: "The request was canceled.",
        ErrorCode.RELEASE_DENIED: "A result exists but may not be released.",
        ErrorCode.RESULT_EXPIRED: "This result is no longer kept.",
        ErrorCode.QUOTA_EXCEEDED: "Your storage quota is full. Delete artifacts to store more.",
        ErrorCode.INTERNAL_ERROR: "The request could not be completed.",
    }
)
"""One fixed sentence per code. Adding a code without a message fails a test."""


class SafeError(Contract):
    """What an untrusted caller is allowed to learn about a failure."""

    code: ErrorCode
    review_id: Identifier | None = None
    """Set only with APPROVAL_REQUIRED, so the caller can follow the review."""

    @computed_field  # type: ignore[prop-decorator]
    @property
    def message(self) -> str:
        return SAFE_MESSAGES[self.code]
