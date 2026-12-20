# ADR-0003: Private network path and TLS

Status: Proposed — owner decision D2, needed before P2

## Context

The Mac must reach the Spark gateway without the gateway being reachable from anywhere else. The
blueprint proposes WireGuard or a private SSH tunnel and lists Tailscale as an approved
alternative. On this Spark, Tailscale is already installed and active; WireGuard tooling is not
installed. The preflight shows three services already listening on all interfaces (22, 3389 and
28734), which are outside this project.

## Proposed decision

- P1: the gateway binds to loopback only. The Mac reaches it through an SSH port-forward. No new
  listening port, no firewall change.
- P2 onward: the gateway binds to the Tailscale interface address only, never to all interfaces,
  with TLS and server identity verification on top of the tailnet's own encryption.
- Backend services (models, databases, apps) bind to loopback or private container networks and
  are never published on the tailnet or LAN.
- Being on the private network grants nothing by itself. Every request is still authenticated and
  authorized.

## Alternatives

WireGuard configured by hand: no third-party coordination service, but needs a privileged install
and firewall changes on this host, which require explicit operator approval.

## Consequences

Tailscale's coordination service becomes part of the connectivity path (not of the data path's
confidentiality, given TLS on top). Tailnet ACLs must restrict which devices can reach the port.
