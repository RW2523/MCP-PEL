# Architecture decision records

One file per decision. A record is **Proposed** until the decision is made, **Accepted** once it is
made and reflected in code, and **Superseded** when a later record replaces it. Decisions that
affect confidentiality, authorization or privileged effects are made by the project owner, not by
the implementer.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-architecture-and-package-boundaries.md) | Architecture and package boundaries | Accepted (P0) |
| [0002](0002-mcp-sdk-and-transport.md) | MCP SDK, protocol revision and transport | Pin accepted (P0); server API choice open until P1 |
| [0003](0003-private-network-and-tls.md) | Private network path and TLS | Proposed — owner decision D2, before P2 |
| [0004](0004-identity-and-token-model.md) | Identity provider and token model | Proposed — owner decision D4, before P2 |
| [0005](0005-policy-engine-and-decision-interface.md) | Policy engine and decision interface | Interface accepted (P0); engine proposed — owner decision D3, before P2 |
| [0006](0006-storage-and-job-queue.md) | Storage and durable job queue | Proposed — P2/P3 |
| [0007](0007-receipts-and-audit.md) | Signed receipts and audit log | Proposed — P2 |
| [0008](0008-error-contract.md) | Error contract | Accepted (P0) |
