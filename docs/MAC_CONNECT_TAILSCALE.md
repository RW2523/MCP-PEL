# Connecting a Mac over Tailscale HTTPS (P2.8)

Status: **on since 2026-12-21**; a Mac with Claude Code passed over it on 2026-12-21, 2026-12-23 and 2026-12-30. This
page is the one-time set-up on the Spark. For using it from a Mac or a phone, see
[CONNECTING.md](CONNECTING.md).

## 1. Owner: two one-time steps

1. Tailscale admin console > **DNS**: make sure MagicDNS is on, then enable **HTTPS Certificates**.
2. On the Spark, in a terminal: `sudo tailscale set --operator=$USER`
   (lets this user manage `tailscale serve`; it does not change who can reach the Spark).

Recommended: in the tailnet access policy, allow only your Mac to reach the Spark on ports 443
and 8443.

## 2. Spark: switch to the tailnet name

```bash
uv run python tools/tailnet_prepare.py   # checks both steps, writes ~/.config/mcp-pel/*.env
make stack-up                            # Keycloak restarts with its public hostname
uv run python tools/keycloak_setup.py    # audience follows the new resource URL
uv run pelctl seed-dev-registry          # registry follows the new issuer
deploy/tailnet/serve.sh enable           # forwards /mcp, /viewer, /workspace, metadata, sign-in
uv run python -m pel_core.gateway        # real mode, core tools only
# The full tool set needs the feature switches; the operator file does not set them:
# PEL_ENABLE_LOCAL_INFERENCE=true PEL_ENABLE_DOCUMENTS=true PEL_ENABLE_IMAGE_GENERATION=true \
#   PEL_ENABLE_AGENTS=true PEL_ENABLE_VIEWER=true uv run python -m pel_core.gateway
# Live vision from the Mac camera (E4): also set PEL_ENABLE_VIEWER=true PEL_ENABLE_LIVE_VISION=true
# PEL_ENABLE_LOCAL_INFERENCE=true, then open https://<spark>.ts.net/viewer/#vision on the Mac
# Private workspace (W1): also set PEL_ENABLE_WORKSPACE=true, then open
# https://<spark>.ts.net/workspace/ on the Mac, a phone or a tablet in the tailnet
```

To stop exposing: `deploy/tailnet/serve.sh disable`.

## 3. Mac: add the server to your MCP host

- Server URL: `https://<spark>.<tailnet>.ts.net/mcp`
- Sign-in: the host discovers Keycloak through
  `https://<spark>.<tailnet>.ts.net/.well-known/oauth-protected-resource/mcp`.
  Client ID `pel-device-mac-1` (public client, authorization code with PKCE, redirect to
  `http://127.0.0.1/*` or `http://localhost/*`). The host must let you enter a pre-registered
  client ID: dynamic client registration is not enabled.
- Synthetic test users only (for example `analyst-a`); their passwords are in the owner-only
  `~/.config/mcp-pel/secrets/dev-identities.json` on the Spark.

## 4. What to check (acceptance test A12)

The table in `docs/P1_MAC_TEST.md` section 4 still applies. Record the host's name and version.
