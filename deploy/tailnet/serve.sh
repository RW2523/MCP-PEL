#!/usr/bin/env bash
# Expose MCP-PEL on this tailnet with Tailscale HTTPS (ADR-0003, P2.8). Tailnet only: this script
# uses `tailscale serve`, never `tailscale funnel`, so nothing is published to the internet.
#
# Only the paths an MCP host needs are forwarded; everything else stays on 127.0.0.1:
#   https://<spark>.ts.net/mcp                                   -> gateway 127.0.0.1:8765
#   https://<spark>.ts.net/.well-known/oauth-protected-resource  -> gateway (RFC 9728 metadata)
#   https://<spark>.ts.net/viewer                                -> managed viewer (owner decision
#                                       2026-12-22, ADR-0024: the Mac camera for live vision)
#   https://<spark>.ts.net/workspace                             -> private workspace (owner
#                                       decision 2026-12-24, ADR-0035: Macs, phones, tablets)
#   https://<spark>.ts.net:8443/realms/mcp-pel                   -> Keycloak sign-in and tokens
#   https://<spark>.ts.net:8443/resources                        -> Keycloak login page assets
# Not forwarded: the operator console, Keycloak's admin console and other realms, PostgreSQL,
# vLLM, anything else.
# Which tailnet devices may connect is decided by the tailnet's access policy (owner).
set -euo pipefail
TS=/usr/bin/tailscale

case "${1:-}" in
  enable)
    "$TS" serve --bg --https=443 --set-path=/mcp http://127.0.0.1:8765/mcp
    "$TS" serve --bg --https=443 --set-path=/.well-known/oauth-protected-resource \
      http://127.0.0.1:8765/.well-known/oauth-protected-resource
    "$TS" serve --bg --https=443 --set-path=/viewer http://127.0.0.1:8765/viewer
    "$TS" serve --bg --https=443 --set-path=/workspace http://127.0.0.1:8765/workspace
    "$TS" serve --bg --https=8443 --set-path=/realms/mcp-pel http://127.0.0.1:18080/realms/mcp-pel
    "$TS" serve --bg --https=8443 --set-path=/resources http://127.0.0.1:18080/resources
    "$TS" serve status
    ;;
  disable)
    "$TS" serve --https=443 off
    "$TS" serve --https=8443 off
    "$TS" serve status
    ;;
  status)
    "$TS" serve status
    ;;
  *)
    echo "usage: $0 enable|disable|status" >&2
    exit 2
    ;;
esac
