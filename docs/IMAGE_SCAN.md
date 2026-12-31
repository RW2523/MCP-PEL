# Container image scan (Trivy)

Run 2026-12-31 20:57 UTC by `tools/image_scan.py` with Trivy 0.77.0 (ARM64 release, SHA-256 checked against the release's checksum list; its sigstore signature was not checked because cosign is not installed). Owner-approved. Only Trivy's vulnerability database was downloaded; images were scanned locally.

Counts are known vulnerabilities in OS packages and language libraries, as critical / high / medium / low; "fixable" means the advisory names a fixed version.

| Image | Pinned in | OS | Found (C / H / M / L) | Fixable (C / H / M / L) | |
|---|---|---|---|---|---|
| `postgres:18.7-trixie@sha256:5bf055c7e002b432aea…b48637fae579` | compose | debian 13.8 | 2 / 115 / 228 / 158 | 1 / 29 / 32 / 4 | |
| `quay.io/keycloak/keycloak:26.8.3@sha256:d4b6ba7…ec92c51bc222` | compose | redhat 9.9 | 0 / 12 / 33 / 32 | 0 / 11 / 4 / 0 | |
| `qdrant/qdrant:v1.20.4-unprivileged@sha256:da8c6…f6d7198a048c` | compose | debian 13.8 | 0 / 84 / 131 / 81 | 0 / 31 / 24 / 11 | |
| `sha256:243875b7603cda346e879cdd14b6a92f0c4fc6df…dbefa5f428b8` | comfyui.sh | ubuntu 24.04 | 47 / 684 / 2152 / 1399 | 29 / 301 / 531 / 661 | |
| `ollama/ollama@sha256:d77166071334b4e4f1047054cb…ef3aeeed896d` | ollama.sh | ubuntu 24.04 | 0 / 2 / 65 / 5 | 0 / 2 / 16 / 0 | |
| `vllm/vllm-openai@sha256:3dbe092ec5b2cef63b6104d…78bbbc38e776` | qwen36-35b-a3b-fp8.sh | ubuntu 22.04 | 133 / 1854 / 4244 / 3414 | 105 / 1202 / 2323 / 2001 | |
| `vllm/vllm-openai@sha256:edd92a635129b3a31b1594a…cfdd2e4ff662` | qwen4-35b-a3b-fp8.sh | ubuntu 24.04 | 47 / 684 / 2152 / 1399 | 29 / 301 / 531 / 661 | |
| `nvcr.io/nvidia/tensorrt-llm/release@sha256:4f30…e544c91f0965` | trtllm-qwen3-8b-fp8.sh | ubuntu 24.04 | 153 / 2580 / 5763 / 4892 | 135 / 2195 / 4496 / 4021 | |
| `quay.io/ai-openshell/supervisor@sha256:9c49eee1…4ef811dd73ee` | openshell lock | debian 13.8 | 0 / 2 / 8 / 9 | 0 / 1 / 5 / 2 | |
| `quay.io/ai-openshell/sandbox@sha256:922a8626cf2…84d3864137cc` | openshell lock | ? | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 | |
| `python@sha256:4c47124a8391cb7a9f571164147d15477…30d7a4478111` | openshell lock | alpine 3.24.2 | 0 / 40 / 38 / 15 | 0 / 40 / 38 / 15 | |
| `prom/prometheus@sha256:61fa7448e788100a03f24106…b0fdf1001096` | monitoring.sh | ? | 0 / 12 / 11 / 0 | 0 / 12 / 11 / 0 | |
| `grafana/grafana@sha256:5fe99657a2489ab275aa5201…c25d44a522fe` | monitoring.sh | alpine 3.24.4 | 0 / 93 / 143 / 13 | 0 / 93 / 143 / 13 | |
| `nvcr.io/nvidia/k8s-device-plugin:v0.20.2@sha256…bbca6732d463` | k3s lock | debian 13.7 | 0 / 41 / 55 / 24 | 0 / 40 / 42 / 13 | |
| `k3s-arm64 v1.36.8+k3s1` (binary) | k3s lock | — | not analysed: Trivy finds no packages in this self-extracting bundle | | |

Most findings in large vendor images (CUDA, PyTorch, vLLM) sit in OS packages and libraries the image ships but MCP-PEL's use does not reach; a finding here is a reason to update the pin after re-running the device tests, not proof of exposure. Every container runs without network egress, as a non-root user, read-only, with no capabilities.

## Assessment (2026-12-31)

382 critical findings, 299 of them fixable. No image changed since 2026-12-23. Why the count rose from 218:

- **153 are in the TensorRT-LLM image** (135 fixable). It was added on 2026-12-24 and scanned now for the first time.
- 11 are new advisories in the vLLM and ComfyUI images. The Qwen4 vLLM and ComfyUI images share one base, so its 47 count twice.
- **29 of those 47 now have a fix**; on 2026-12-23 none had. A newer base image is worth taking.

The findings that are new since 2026-12-23 were counted, not examined one by one. Recommended order of refresh, each a download that
needs the owner's approval: PostgreSQL, the sandbox's Python, Grafana and Prometheus (no GPU needed to test them); then vLLM and
ComfyUI, the Qwen3.6 fallback and TensorRT-LLM (hardware tests, so after the cooling gate). If TensorRT-LLM has no better image,
leave it stopped: Ollama already serves almost every text request.

## Assessment (2026-12-23, kept as history)

218 critical in total, all in four images: PostgreSQL (2), the Qwen4 vLLM and ComfyUI images,
which share one CUDA base (43 each), and the Qwen3.6 fallback's older vLLM nightly (130). Since
2026-12-21 the counts moved only with new advisories (PostgreSQL high 102 → 114, Keycloak high
3 → 12); no pin changed.

| Image | What matters | Action |
|---|---|---|
| PostgreSQL 18.7 | 2 critical: `libxml2` (crafted XML; MCP-PEL never passes XML to the database) and `gosu`'s Go runtime (TLS checks; gosu opens no connection); 1 now fixable | Not reachable here. Refresh the pin, then re-run the services suite and the backup drill |
| Qwen4 vLLM and ComfyUI | 43 critical, **none fixable yet** | Watch upstream; re-scan with each new pin |
| Qwen3.6 vLLM (fallback) | 130 critical, **80 fixable** in a newer image | Move the fallback to a newer image (a pull needs approval), then re-run its device test and PEL-Bench |
| Python image for OpenShell agent code | 38 high, **all fixable** | Refresh the pin (approval), re-run the OpenShell device tests |
| Grafana 13.3.4 | 93 high, **all fixable** in a newer Alpine base | Refresh the pin (approval). It listens on 127.0.0.1 only, on the no-egress network, and reads only the Prometheus data source |
| Prometheus v3.13.7 | 12 high, all fixable | Refresh with Grafana. It scrapes one target, the console's `/metrics` |
| NVIDIA device plugin v0.20.2 (K3s mode) | 41 high, 40 fixable | Refresh the pin (approval) and re-run `make k3s-verify` |
| Keycloak, Qdrant, Ollama, OpenShell supervisor and sandbox | no critical | Next routine pin refresh |
| K3s v1.36.8 binary | not analysed (see the table) | Track K3s security releases; its pinned SHA-256 is checked at install |

Every MCP-PEL container runs without outbound network access, as a non-root user, read-only and
without capabilities; the K3s pods pass the `mcp-pel-pods` admission policy. These findings are a
reason to refresh pins, not evidence of exposure. Refreshing any pin is an image download, so it
waits for the owner's approval. Tracked as R58 in `docs/MVP_REMEDIATION_PLAN.md`.
