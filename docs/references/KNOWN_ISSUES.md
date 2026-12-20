# Known issues

Each entry: what happens, where it was seen, what to do. Newest first within a section.

## Platform and environment

- **`nvidia-smi` reports GPU memory as `N/A`.** DGX Spark has unified memory. Use OS available memory
  and measured peaks for scheduling (seen 2026-12-20).
- **Tailscale HTTPS certificates are not enabled on this tailnet** (`CertDomains` is empty). TLS on
  the tailnet needs either that feature turned on in the admin console (owner action) or a private
  CA for this project. The Tailscale playbook does not cover this. Open; needed before P2.8.
- **`NVIDIA/OpenShell` redirects to `ai-openshell/openshell`.** Use the new location; re-check
  before P7.
- **Claude Code's safety check refuses commands whose text contains removals it cannot parse**
  (for example `docker compose down` inside a Makefile heredoc, or `${VAR:?}` in a `sed` command).
  Edit files with the editor tool, and use `docker compose stop` for the stack target.

## Services

- **PostgreSQL running as a non-root user** logs `chmod: changing permissions of
  '/run/postgresql': Operation not permitted` at start. Harmless. It runs as the host user so the
  mode-600 secret files stay unreadable to other accounts.
- **Keycloak logs `relation "migration_model" does not exist` on first boot.** Expected: it checks
  for its tables before creating them.
- **Keycloak's key set also contains an encryption key** (`use: enc`, `RSA-OAEP`). The token
  validator accepts only `kty: RSA`, `use: sig`, RS256, 2048 bits or more.
- **Password grant is deprecated in OAuth 2.1.** It is enabled only on the `pel-test-runner` and
  `pel-unenrolled` clients, for synthetic users in automated tests. A real MCP host uses
  `pel-device-mac-1` (authorization code with PKCE).

## MCP SDK (`mcp==2.4.0`)

Details and the matching controls are in ADR-0002. In short: the SDK does not validate tool
arguments, does not block calls to unlisted tools, and logs the message of an exception that
escapes a handler. `AuthSettings.validate_token_resource` defaults to off; MCP-PEL sets it on.
