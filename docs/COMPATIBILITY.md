# Compatibility (P9)

What MCP-PEL has been run with, and what it has not. "Tested" means an automated or recorded run
on this DGX Spark; anything else is labelled. Protocol compatibility is not feature completeness:
a host that speaks MCP may still not show structured results, progress or errors well.

## MCP protocol and hosts

| Host or client | Version | Transport | Result | Evidence |
|---|---|---|---|---|
| Official MCP Python SDK client | `mcp==2.4.0` (pinned) | Streamable HTTP, protocol 2026-07-28 | **tested**: discovery, typed calls, errors, denials | `tests/integration/test_mcp_http.py` |
| Official MCP Python SDK client | `mcp==2.4.0` | Streamable HTTP, protocol 2025-11-25 | **tested** (same suite, both versions) | same |
| Raw JSON-RPC over HTTP | — | POST /mcp, JSON responses | **tested** (services, browser harness) | `tests/services/*` |
| Claude Code on macOS | 2.1.353 | Streamable HTTP over Tailscale HTTPS, OAuth with the pre-registered PKCE client | **tested** 2026-12-21: sign-in, discovery, aggregate with receipt, refusals, expiry, revocation | `docs/MVP_ACCEPTANCE_REPORT.md` section 11 |
| Claude Desktop or claude.ai connectors | — | — | **not reachable by design**: their remote connectors call from Anthropic's cloud, which cannot reach a private tailnet; a local bridge (for example `mcp-remote`) would be needed, untested | — |
| SSE transport, stdio | — | — | **unsupported** by design: Streamable HTTP only, stateless, JSON responses | `test_only_the_mcp_endpoint_exists` |

Server behaviour a host should expect: tools only (no resources, prompts or sampling); closed
input and output schemas; long work returns a job id to poll with `get_job_status` and
`get_job_result`; errors are fixed codes with fixed messages; a 401 needs a fresh token.

## This Spark

| Component | Version | Status |
|---|---|---|
| DGX OS / Ubuntu / kernel | 7.2.3 / 24.04.4 / 6.17.0-1026-nvidia | measured |
| GPU, driver, CUDA | GB10 (SM121), 580.159.03, CUDA 13.0 | measured |
| Docker, Compose, NVIDIA Container Toolkit | 29.2.1, v5.0.2, 1.19.1 | measured |
| Python, uv | 3.13.11, 0.10.12 | measured |
| Node | 22.23.1 (console build only) | measured |

## Applications and models

Each row is device-verified on this Spark unless it says otherwise; the full table with labels is
in `docs/STATUS.md` (adapter status) and `docs/references/HARDWARE_COMPATIBILITY.md`.

| Component | Version | Status |
|---|---|---|
| PostgreSQL, Keycloak, Qdrant | 18.7, 26.8.3, 1.20.4 (ARM64, by digest) | running, service-tested |
| Ollama with Qwen4-35B-A3B and nomic-embed-text | 0.40.25 | device-verified |
| vLLM with Qwen4-35B-A3B-FP8 (planner), text-only | 0.36.0rc1 nightly | device-verified; vision needs driver R595+ (unsupported here) |
| vLLM with Qwen3.6-35B-A3B-FP8 (fallback) | 0.19.2rc1 | Device-verified, hardened profile (2026-12-21, `tests/spark/test_qwen36_device.py`); PEL-Bench ran with the earlier profile on 2026-12-20 |
| ComfyUI with DreamShaper 8 | 0.28.2 | device-verified |
| NVIDIA OpenShell | 0.1.12 | device-verified; 0.1.13 unsupported (no Docker driver) |
| TensorRT-LLM with Qwen3-8B FP8 | 1.3.0rc13 | device-verified; cannot serve Qwen4 or Qwen3.6 |
| ComfyUI with Wan 2.2 TI2V 5B (video) | 0.28.2 | device-verified for text to video at 832x480 only |
| Console, viewer and workspace UI | React 19.3, Vite 8.4, TypeScript 7.1 | built; browser-tested on Chromium 156 (ARM64) |

## Browsers

Tested: headless Chromium 156 (ARM64) at desktop, tablet and phone sizes. Not tested: Safari, Firefox, and
any real Mac, iPhone or Android browser. The pages use
standard DOM and fetch only, with no browser storage.
