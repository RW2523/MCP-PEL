# ADR-0003: Private network path and TLS

Status: Accepted by the owner on 2026-12-20 (decision D2: Tailscale with TLS on top; P2.8:
Tailscale HTTPS). Prepared and tested on loopback; switching on waits for two owner steps.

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

## P2.8 decision: Tailscale HTTPS (owner, 2026-12-20)

TLS comes from Tailscale's own certificates for the Spark's MagicDNS name. Design:

- **Nothing binds beyond loopback.** PostgreSQL, Keycloak and the gateway stay on `127.0.0.1`.
  `tailscale serve` terminates TLS on the tailnet interface and forwards to loopback. `tailscale
  funnel` (public internet) is never used; a test enforces it.
- **Only four paths are forwarded** (`deploy/tailnet/serve.sh`): `/mcp` and
  `/.well-known/oauth-protected-resource` on port 443 to the gateway, `/realms/mcp-pel` and
  `/resources` on port 8443 to Keycloak. Keycloak's admin console and other realms are not.
- **Addresses are settings, restricted by validation**: `PEL_PUBLIC_URL` (https `*.ts.net` or
  loopback), `PEL_ISSUER_URL` (same rule), `PEL_ISSUER_KEYS_URL` (loopback only, so the gateway reads
  Keycloak's keys directly). They live in the owner-only `~/.config/mcp-pel/pel.env`; Keycloak's
  public hostname in `~/.config/mcp-pel/stack.env`. Both are written by `tools/tailnet_prepare.py`,
  which first checks the two prerequisites below.
- **Host header allowlist**: loopback plus exactly the configured tailnet name; nothing else.
- **Tokens**: Keycloak's hostname becomes `https://<spark>.ts.net:8443`, so `iss` changes; the
  audience becomes `https://<spark>.ts.net/mcp`. `keycloak_setup.py` updates the audience mapper
  and `pelctl seed-dev-registry` updates the registry's issuer.
- **Who may connect** is the tailnet access policy's decision (owner). Being on the tailnet still
  grants nothing without a valid token, an enrolled client and a policy permit.

Owner prerequisites (not done yet): enable *HTTPS Certificates* in the Tailscale admin console
(DNS page), and once run `sudo tailscale set --operator=$USER` so the project user can manage
`tailscale serve`. Recommended: restrict the tailnet policy so only the enrolled Mac reaches the
Spark on ports 443 and 8443.

## Consequences

Tailscale's coordination service becomes part of the connectivity path (not of the data path's
confidentiality, given TLS on top). Tailnet ACLs must restrict which devices can reach the port.
