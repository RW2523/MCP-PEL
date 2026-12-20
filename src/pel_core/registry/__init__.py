"""Capability registry: the closed set of things the gateway can expose."""

from __future__ import annotations

from collections.abc import Iterable
from types import MappingProxyType

from pel_core.schemas import CapabilityDefinition


class CapabilityRegistry:
    """An immutable name-to-definition map. Nothing can be registered at runtime."""

    def __init__(self, definitions: Iterable[CapabilityDefinition]) -> None:
        by_name: dict[str, CapabilityDefinition] = {}
        for definition in definitions:
            if definition.name in by_name:
                raise ValueError(f"duplicate capability: {definition.name}")
            by_name[definition.name] = definition
        self._by_name = MappingProxyType(by_name)

    def get(self, name: str) -> CapabilityDefinition | None:
        return self._by_name.get(name)

    def all(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(self._by_name.values())


__all__ = ["CapabilityRegistry"]
