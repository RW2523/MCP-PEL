# ADR-0003: Private network path and TLS

Status: Accepted by the owner on 2026-12-20 (decision D2: Tailscale with TLS on top). The
bind to the tailnet interface is a separate operator approval and has not been done.

## Context

The Mac must reach the Spark gateway without the gateway being reachable from anywhere else. The
blueprint proposes WireGuard or a private SSH tunnel and lists Tailscale as an approved
alternative. On this Spark, Tailscale is already installed and active; WireGuard tooling is not
installed. The preflight shows three services already listening on all interfaces (22, 3389 and
28734), which are outside this project.

## Decision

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

## Found while starting P2

`tailscale status` on the Spark reports no certificate domains, so Tailscale's own HTTPS
certificates are not enabled for this tailnet. TLS therefore needs either that feature switched
on in the tailnet admin console (an owner action) or a private certificate authority for this
project, whose key is a new secret. That choice is asked for before the bind, not made silently.

## Consequences

Tailscale's coordination service becomes part of the connectivity path (not of the data path's
confidentiality, given TLS on top). Tailnet ACLs must restrict which devices can reach the port.
