"""MCP-PEL core: a policy-governed private execution layer for MCP.

Modular monolith. Subpackages map to the logical modules in the blueprint
(gateway, identity, policy, registry, runtime, guard, audit, ...) and are
added phase by phase. See docs/ADR/0001-architecture-and-package-boundaries.md.
"""

__version__ = "0.4.0rc1"
