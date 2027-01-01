# Hardware compatibility

Facts measured on this machine, with the date. Re-measure before relying on anything older than
the phase in progress. Nothing here was taken from a vendor page without checking.

## The machine (measured 2026-12-20, read-only)

| Item | Value | How measured |
|---|---|---|
| System | NVIDIA DGX Spark | preflight |
| Architecture | aarch64 | `uname -m` |
| OS | DGX OS 7.2.3, Ubuntu 24.04.4, kernel 6.17.0-1026-nvidia | `/etc/os-release`, `uname -r` |
| CPU | 20 cores | `nproc` |
| Memory | 127.6 GB total, about 121 GB available at idle; 16 GB swap | `/proc/meminfo` |
| Firmware | embedded controller 3.13.7 (`0x03000d07`), SoC 2.158.15 (`0x02009e0f`), USB-C power `0x00000519`; updated 2027-01-01, driver and kernel unchanged. Real models on it so far: one Ollama text load only | `fwupdmgr get-devices` |
| GPU | GB10, compute capability 12.1 (SM121), driver 580.159.03 | `nvidia-smi --query-gpu=driver_version,compute_cap` |
| GPU memory reporting | `N/A` (unified memory) | `nvidia-smi --query-gpu=memory.total` |
| CUDA | 13.0 (12.8 also present) | toolkit paths |
| Containers | Docker 29.2.1, Compose v5.0.2, NVIDIA Container Toolkit 1.19.1, nvidia runtime | `docker version`, `nvidia-ctk --version` |
| Disk | 3.7 TB, about 1.8 TB free | `df` |
| Python | 3.13.11 (miniconda), 3.12.3 (system); uv 0.10.12 | |
| Network | Tailscale 1.104.5 running; Tailscale HTTPS certificate domain enabled by the owner on 2026-12-21 (`spark-3300.taildeea10.ts.net`; none on 2026-12-20) | `tailscale status --json` |

Consequence: schedule from operating-system available memory and measured peaks, never from
`nvidia-smi` memory figures, which are not available here.

## Component status on ARM64

| Component | Version | ARM64 evidence | State |
|---|---|---|---|
| Python packages (mcp, pydantic, sqlalchemy, alembic, starlette, uvicorn) | pinned in `uv.lock` | installed and tested here | verified |
| `psycopg[binary]` | 3.3.10 | aarch64 manylinux wheel installed and used here | verified |
| `cedarpy` | 4.12.2 | aarch64 cp313 wheel installed and used here | verified |
| TensorRT-LLM image | `nvcr.io/nvidia/tensorrt-llm/release:1.3.0rc13`, arm64 digest `sha256:4f30c464ead6…` (35.6 GB unpacked; PyTorch 2.11 NV 26.02) | pulled here 2026-12-24 (owner approved); `trtllm-serve` serves `nvidia/Qwen3-8B-FP8` on the GB10 (cold start 77 s, 19.1 GiB, 22 tok/s); Qwen4 not registered, Qwen3.6 FP8 fails on auto-deploy (BF16 only); F2 device test passed | verified (Qwen3-8B FP8) |
| poppler-utils (`pdftotext`) | 24.02.0-1ubuntu9.9, DGX OS package | arm64 package already installed; runs inside MCP-PEL's confined document step (F1, 2026-12-24) | verified |
| PostgreSQL image | 18.7-trixie (digest pinned) | arm64 variant pulled and running here | verified |
| Keycloak image | 26.8.3 (digest pinned) | arm64 variant pulled and running here | verified |
| Ollama (installed) | 0.15.4, service off and disabled; 109 GB of models in `~/.ollama` | untouched | not used |
| Ollama (MCP-PEL container) | 0.40.25, digest-pinned; `qwen4:35b-a3b` and `nomic-embed-text` | GPU via cuda_v13; text, vision and embeddings work; about 55 GiB held with both loaded | **verified 2026-12-20** |
| Any GPU workload | — | first inspection (2026-12-20) ran none; the rows below record the GPU runs since | see below |
| vLLM (host, miniconda) | 0.16.0 | present, not this project's | not used |
| vLLM images | `cu130-nightly` = vLLM 0.19.2rc1 / CUDA 13.0; `latest` = vLLM 0.15.1 / CUDA 12.9; arm64 | versions read inside the images | `cu130-nightly` ran Qwen3.6 on the GB10 (verified 2026-12-20); both too old for Qwen4 |
| Qwen4-35B-A3B vision encoder | — | recipe: needs driver R595+ (CUDA 13.2) | **unsupported on this driver**; text-only |
| Qwen3.6-35B-A3B-FP8 on vLLM 0.19.2rc1 | revision `c653bba4` | served on the GB10, utilization 0.5: 33.4 GiB weights, 24.0 GiB KV cache, about 62 GiB held in total | **verified 2026-12-20** (PEL-Bench) |
| vLLM nightly image | 0.36.0rc1, PyTorch 2.14 / CUDA 13.2, digest `sha256:edd92a63…` | pulled 2026-12-20; ran on driver R580 (CUDA 13.0) text-only without errors | **verified 2026-12-20** for text-only serving |
| Qwen4-35B-A3B-FP8 on vLLM 0.36.0rc1 | revision `96ea0a85` | GB10, utilization 0.6: 35.7 GiB weights, 15.6 GiB NVFP4 KV cache, N-gram table in host memory, about 75 GiB held | **verified 2026-12-20** (PEL-Bench) |

| vLLM 0.36.0rc1 nightly, hardened (P4.4) | Qwen4-35B-A3B-FP8, text-only | runs as uid 1000 with a read-only root and no capabilities; ready in 123–160 s (compile cache warm/cold); about 76 GiB held | **verified 2026-12-21** |
| ComfyUI 0.28.2 (MCP-PEL image on vLLM's PyTorch 2.14 +cu132, Python 3.14) | DreamShaper 8 (SD 1.5) | GB10 via cudaMallocAsync; 512×512 in about 4 s; about 5.3 GiB held | **verified 2026-12-21** |
| ComfyUI 0.28.2 (the same image, no change) | Wan 2.2 TI2V 5B fp16, umt5-xxl fp8, Wan 2.2 VAE | GB10; 480p 3 s clip in 85 s; up to 26 GiB of unified memory; H.264 MP4 via PyAV libx264 | **verified at 480p 2026-12-24**; 720p not yet measured |
| Qdrant 1.20.4 (unprivileged) | vectors for document search | CPU only; loopback | **verified 2026-12-21** |
| OpenShell 0.1.12 (gateway, supervisor, sandbox, Docker driver; ARM64 release binaries) | agent sandboxes | gateway as a user service; Docker driver; Landlock ABI 7 and seccomp enforced in the workload; about 1.5 s per sandbox | **verified 2026-12-21** |
| OpenShell 0.1.13 | — | release ships no Docker driver (#6705); gateway cannot start with Docker | **unsupported** (upstream packaging) |
| K3s v1.36.8+k3s1 (ARM64 binary, offline images; containerd 2.3.8-k3s1.36) | orchestrated mode (E6) | single node, flannel host-gw, CoreDNS and extras off; node Ready within seconds of start | **verified 2026-12-22** |
| NVIDIA k8s-device-plugin v0.20.2 (with Container Toolkit 1.19.1, runtime class `nvidia`) | GPU in K3s pods | GB10 advertised as 4 time-sliced `nvidia.com/gpu` shares; `nvidia-smi -L` in a pod sees the GB10 | **verified 2026-12-22** |
| k8s-device-plugin before v0.17.4 | — | exits on GB10: NVML reports no dedicated GPU memory (gpu-operator#1794) | **unsupported** |
| NVIDIA DRA driver (k8s-dra-driver-gpu) | — | kubelet plugin fails on GB10 (`GetMemoryInfo` not supported, dra-driver-nvidia-gpu#1073) | **unsupported** (not used) |
| Prometheus v3.13.7 (official ARM64 image, pinned) | monitoring (ADR-0030) | on the no-egress network, loopback 9090; scrapes the console's `/metrics` | **verified 2026-12-22** |
| Grafana 13.3.4 (official ARM64 image, pinned) | monitoring dashboards | on the no-egress network, loopback 3000; outbound features off; `database: ok` | **verified 2026-12-22** |
| Confined adapter steps (Landlock ABI 7 net rules, seccomp, systemd user scopes: cpu, memory, pids delegated; no io controller) | model, document and image steps (ADR-0029) | one model port only; memory cap, CPU quota and process cap enforced | **verified 2026-12-22** |


## Thermal behaviour under sustained GPU load (measured 2026-12-25)

| Reading | Idle (2026-12-24) | Idle (2026-12-25) | Wan 480p video, last 30 s before a freeze |
|---|---|---|---|
| GPU temperature | 43–45 °C | 61–62 °C | 83–88 °C |
| ACPI thermal zones (hottest) | 48 °C | 64–65 °C | 95–98 °C, climbing |
| GPU power | ~10 W | ~13 W | 70–89 W, 96 % use |
| Clock-event reasons | none | none | thermal slowdown (0x20, 0x04, 0x48, 0x68) |
| MemAvailable | ~116 GiB | ~117 GiB | ~98 GiB |

The system froze three times under this load; see `KNOWN_ISSUES.md`. The board went from 64 °C
to 94 °C within 10 s of load (about 90 W). Since 2026-12-26 the gateway's heat guard holds GPU
work at 80 °C and stops it at 90 °C (`pel_core.system.heat`). Idle on 2026-12-26 01:50: GPU
57 °C, zones 56–60 °C, 12 W.
\n

## Speech on the processor (measured 2026-12-30, ADR-0050)

sherpa-onnx 2.0.4 (ARM64 wheel, CPU), Parakeet TDT 0.6B v3 int8 and Kokoro 82M v1.0: **verified** through the gateway.
The GB10 has ten fast cores (Cortex-X925) and ten efficient ones (Cortex-A725); `cpu_capacity` under
`/sys/devices/system/cpu` tells them apart. On the fast cores, speaking 872 characters took the board to 83 °C; on the
efficient ones it stays at 53 °C, so the speech step uses only those. Times are in [BENCHMARKS.md](../BENCHMARKS.md).
