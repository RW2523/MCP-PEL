"""Typed contracts shared by every module. See docs/ADR/0008-error-contract.md."""

from pel_core.schemas._base import Contract, FieldName, Identifier, UtcDatetime
from pel_core.schemas.capability import CapabilityDefinition, SideEffectClass
from pel_core.schemas.context import RecipientProfile, TrustedContext
from pel_core.schemas.errors import SAFE_MESSAGES, ErrorCode, SafeError
from pel_core.schemas.policy import (
    DecisionEffect,
    Obligation,
    PolicyCheck,
    PolicyDecision,
    ReasonCode,
)
from pel_core.schemas.release import (
    OutputContract,
    ReleaseEnvelope,
    ReleaseFormat,
    ReleaseInfo,
)

__all__ = [
    "SAFE_MESSAGES",
    "CapabilityDefinition",
    "Contract",
    "DecisionEffect",
    "ErrorCode",
    "FieldName",
    "Identifier",
    "Obligation",
    "OutputContract",
    "PolicyCheck",
    "PolicyDecision",
    "ReasonCode",
    "RecipientProfile",
    "ReleaseEnvelope",
    "ReleaseFormat",
    "ReleaseInfo",
    "SafeError",
    "SideEffectClass",
    "TrustedContext",
    "UtcDatetime",
]
