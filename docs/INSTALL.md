# Installing MCP-PEL on a DGX Spark, and connecting a Mac

This is the order that was used on the reference Spark. Each step names what it downloads or
changes, so it can be approved before it runs. Synthetic data only until the release gates in
`docs/SECURITY_TESTS.md` and an independent review say otherwise.

## 0. Check the machine (changes nothing)

```bash
make spark-preflight
```

Needs: aarch64, a GB10 GPU with driver 580 or later, Docker with the NVIDIA runtime, about 200 GB of
free disk for the models, Python 3.12+ and [uv](https://docs.astral.sh/uv/). MCP-PEL never touches
other workloads on the Spark: its containers, networks and folders are all named `mcp-pel`.

## 1. Code and Python environment

```bash
make bootstrap    # .venv from uv.lock (downloads the pinned Python packages)
make check        # lint, types, offline tests, secret scan
```

## 2. Backing services (PostgreSQL, Keycloak, Qdrant)

Downloads three ARM64 images pinned by digest (about 0.7 GB). They listen on 127.0.0.1 only, on a
network with no outbound route and no outside DNS.

```bash
make stack-up                          # creates owner-only secrets in ~/.config/mcp-pel/secrets
uv run python tools/stack_roles.py     # on a database created before 2026-12-23 (pel_console, pel_hr)
uv run alembic upgrade head
uv run python tools/keycloak_setup.py  # synthetic users and clients; secrets stay owner-only
uv run pelctl generate-receipt-key
uv run pelctl load-synthetic
uv run pelctl seed-dev-registry
make test-services
```

## 3. Optional: local models and applications

Each is off until its switch is set (see `.env.example`). Downloads need the owner's approval:

| Feature | Downloads | Profile and records |
|---|---|---|
| `PEL_ENABLE_LOCAL_INFERENCE` | Ollama image (2.6 GB) and models; vLLM nightly image and Qwen4-35B-A3B-FP8 weights (about 35 GB) | `deploy/model-profiles/`, `docs/references/MODEL_SELECTION.md` |
| `PEL_ENABLE_DOCUMENTS` | nothing more (Qdrant is in the stack) | ADR-0013 |
| `PEL_ENABLE_IMAGE_GENERATION` | ComfyUI build and DreamShaper 8 (2 GB) | `deploy/comfyui/`, ADR-0014 |
| `PEL_ENABLE_AGENTS` | OpenShell 0.1.12 binaries (about 92 MB) and three images (about 36 MB) | `deploy/openshell/`, ADR-0017 |
| `PEL_ENABLE_SPEECH` | Parakeet (672 MB) and Kokoro (354 MB) in `~/.local/share/mcp-pel/models/speech/`, checked against `deploy/model-profiles/speech-models.lock.json` | ADR-0050 |
| `PEL_ENABLE_VIEWER` | nothing more | ADR-0018 |

For OpenShell, after downloading and checking the files named in
`deploy/openshell/openshell.lock.json`:

```bash
uv run python tools/openshell_setup.py install
make openshell-start
make openshell-verify
```

`make spark-smoke` runs the device tests; each starts and then stops what it needs.

## 4. The gateway, the console and the viewer

```bash
uv run python -m pel_core.gateway      # MCP on 127.0.0.1:8765/mcp; the viewer at /viewer when on
make console-install                   # pinned npm packages, no install scripts
make console-build
make console-run                       # operator console on 127.0.0.1:8766
make test-browser                      # browser tests per role
```

**Always on** (owner, 2027-01-01): `make gateway-install` runs the gateway as a user service that starts with the Spark and again
after a failure, with text, documents, pictures, video (480p), live camera, speech, agents, the viewer and the workspace. The
switches are in `deploy/systemd/mcp-pel-gateway.service`. It starts the OpenShell gateway too, which agents need.

```bash
systemctl --user status mcp-pel-gateway     # is it running?
journalctl --user -u mcp-pel-gateway -n 50  # its log
systemctl --user stop mcp-pel-gateway       # before the services, browser and device tests
make gateway-uninstall                      # no longer always on
```

The chat's model is loaded when the gateway starts, and answers one practice question (about a minute and a half) and stays loaded (`PEL_KEEP_TEXT_MODEL_LOADED` in the service
file, ADR-0061). The other models start on the first use and are unloaded after 15 idle minutes.
Written answers appear in the chat while the model writes them (`PEL_STREAM_TEXT_ANSWERS`, ADR-0063).
Someone still needs a grant (at most 24 hours) before anything is answered.

## 5. Connect a Mac

Two ways, both keeping the gateway itself on loopback:

- **Tailscale HTTPS** (preferred; P2.8): two one-time owner steps, then
  `docs/MAC_CONNECT_TAILSCALE.md`. Not yet switched on.
- **SSH tunnel** for a first test: `docs/P1_MAC_TEST.md`.

Then add `https://<spark>.<tailnet>.ts.net/mcp` (or `http://127.0.0.1:8765/mcp` through the tunnel)
to the Mac's MCP host, and sign in with an account created in MCP-PEL's Keycloak.

## 6. Keep it safe

- `uv run python tools/backup.py backup` regularly, and copy `~/.config/mcp-pel/secrets/backup_key`
  somewhere other than the backups. Check a backup with `tools/backup.py drill <file>`.
- `uv run python tools/sbom.py --check` after any dependency change.
- Read `docs/LIMITATIONS.md` before putting anything but synthetic data on the Spark.
