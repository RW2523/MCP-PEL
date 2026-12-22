"""The egress gateway (E5b, ADR-0027): MCP-PEL's one path beyond loopback."""

from pel_core.egress.client import EgressClient, EgressRefused, EgressResponse
from pel_core.egress.destinations import (
    Destination,
    DestinationError,
    OwnerEgress,
    load_destinations,
    load_owner_egress,
)

__all__ = [
    "Destination",
    "DestinationError",
    "EgressClient",
    "EgressRefused",
    "EgressResponse",
    "OwnerEgress",
    "load_destinations",
    "load_owner_egress",
]
