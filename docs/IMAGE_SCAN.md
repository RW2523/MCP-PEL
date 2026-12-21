# Container image scan (Trivy)

Run 2026-12-21 18:07 UTC by `tools/image_scan.py` with Trivy 0.77.0 (ARM64 release, SHA-256 checked against the release's checksum list; its sigstore signature was not checked because cosign is not installed). Owner-approved. Only Trivy's vulnerability database was downloaded; images were scanned locally.

Counts are known vulnerabilities in OS packages and language libraries, as critical / high / medium / low; "fixable" means the advisory names a fixed version.

| Image | Pinned in | OS | Found (C / H / M / L) | Fixable (C / H / M / L) | |
|---|---|---|---|---|---|
| `postgres:18.7-trixie@sha256:5bf055c7e002b432aea…b48637fae579` | compose | debian 13.8 | 2 / 102 / 199 / 154 | 1 / 29 / 32 / 4 | |
| `quay.io/keycloak/keycloak:26.8.3@sha256:d4b6ba7…ec92c51bc222` | compose | redhat 9.9 | 0 / 3 / 32 / 32 | 0 / 0 / 1 / 0 | |
| `qdrant/qdrant:v1.20.4-unprivileged@sha256:da8c6…f6d7198a048c` | compose | debian 13.8 | 0 / 80 / 88 / 74 | 0 / 30 / 16 / 7 | |
| `sha256:243875b7603cda346e879cdd14b6a92f0c4fc6df…dbefa5f428b8` | comfyui.sh | ubuntu 24.04 | 43 / 611 / 1983 / 1219 | 0 / 16 / 78 / 53 | |
| `ollama/ollama@sha256:d77166071334b4e4f1047054cb…ef3aeeed896d` | ollama.sh | ubuntu 24.04 | 0 / 2 / 62 / 5 | 0 / 2 / 9 / 0 | |
| `vllm/vllm-openai@sha256:3dbe092ec5b2cef63b6104d…78bbbc38e776` | qwen36-35b-a3b-fp8.sh | ubuntu 22.04 | 130 / 1798 / 4119 / 3286 | 80 / 960 / 1959 / 1568 | |
| `vllm/vllm-openai@sha256:edd92a635129b3a31b1594a…cfdd2e4ff662` | qwen4-35b-a3b-fp8.sh | ubuntu 24.04 | 43 / 611 / 1983 / 1219 | 0 / 16 / 78 / 53 | |
| `quay.io/ai-openshell/supervisor@sha256:9c49eee1…4ef811dd73ee` | openshell lock | debian 13.8 | 0 / 1 / 9 / 9 | 0 / 1 / 5 / 2 | |
| `quay.io/ai-openshell/sandbox@sha256:922a8626cf2…84d3864137cc` | openshell lock | ? | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | |
| `python@sha256:4c47124a8391cb7a9f571164147d15477…30d7a4478111` | openshell lock | alpine 3.24.2 | 0 / 37 / 39 / 15 | 0 / 37 / 39 / 15 | |

Most findings in large vendor images (CUDA, PyTorch, vLLM) sit in OS packages and libraries the image ships but MCP-PEL's use does not reach; a finding here is a reason to update the pin after re-running the device tests, not proof of exposure. Every container runs without network egress, as a non-root user, read-only, with no capabilities.

## Assessment (2026-12-21)

| Image | What matters | Action |
|---|---|---|
| PostgreSQL 18.7 | 2 critical: `libxml2` CVE-2026-6653, a crash on crafted XML, no fix yet (MCP-PEL never passes XML to the database); `gosu`'s Go runtime CVE-2025-68121, TLS certificate checks (gosu only drops privileges at start and opens no connection) | Neither reachable here. Update the pin when Debian ships the fix |
| Qwen4 vLLM (planner) and ComfyUI (built on the same base) | 43 critical, **none with a fix available yet** | Watch upstream; re-scan with each new pin |
| Qwen3.6 vLLM (fallback, older nightly on Ubuntu 22.04) | 130 critical, **80 fixable** in a newer image | Move the fallback to a newer image (a pull needs approval), then re-run its device test |
| Python workload image for OpenShell agent code | 37 high, **all fixable** in a newer Alpine-based pin | Update the pin (a pull needs approval), then re-run the OpenShell device tests |
| Keycloak, Qdrant, Ollama, OpenShell supervisor and sandbox | no critical; a few high (Qdrant 30 fixable) | Update with the next routine pin refresh |

Every container runs without outbound network access and without capabilities, as a non-root
user, so the findings above are not reachable from outside the Spark. This is a reason to refresh
pins, not evidence of exposure. Recorded as R58 in `docs/MVP_REMEDIATION_PLAN.md`.
