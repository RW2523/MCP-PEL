# ADR-0028: Orchestrated mode on a locked-down K3s (E6)

Status: Accepted (2026-12-22). The owner installed K3s v1.36.8+k3s1 with the reviewed installer;
GPU, identities, admission and pod network lockdown are device-verified; Ollama runs in both modes
behind the same adapter. Standalone (Docker) stays the default.

## Context

The extended requirements (section 6) ask for a standalone mode (Docker) and an orchestrated mode
(Kubernetes), with the same MCP-PEL interfaces, job lifecycle and security policies, every
component validated on the DGX Spark before adoption, and orchestration actions 81–90 for
operators only. The roadmap (E6) adds: no pod reaches the gateway's backends or the internet
except through MCP-PEL; the same test suites pass in both modes.

Measured before the install (2026-12-22):

- DGX OS (Ubuntu 24.04.4, kernel 6.17.0-1026-nvidia), aarch64, GB10, driver 580.159.03, CUDA 13.0.
- Docker 29.2.1 with the `nvidia` runtime; NVIDIA Container Toolkit 1.19.1 installed; a CDI spec
  for the GPU already in `/var/run/cdi/nvidia.yaml`.
- No Kubernetes, kubectl or Helm; ports 6443, 6444, 10010, 10248–10259 free.
- `br_netfilter` not loaded; `net.ipv4.conf.all.route_localnet = 0`.
- No passwordless sudo: every privileged step is the owner's.

References read:

- NVIDIA's DGX Spark playbooks (`dgx-spark-playbooks` @ `c2de3cef`): none uses Kubernetes. Every
  multi-node and serving recipe (`playbook-vllm-cluster`, `playbook-multi-sparks-through-switch`)
  uses Docker. So there is no NVIDIA playbook to follow here; K3s's and NVIDIA's own
  Kubernetes docs are the references.
- NVIDIA `k8s-device-plugin`: releases before v0.17.4 exit on GB10 ("error getting device
  memory: Not Supported", NVML has no dedicated-memory figure on unified memory). This is
  `gpu-operator#1794` (closed); v0.20.2 (2026-11-17) is the current release.
- NVIDIA GPU Operator v26.7.3: on DGX OS it would be told to disable its driver and toolkit
  (both preinstalled), leaving only the device plugin and validators. Not used: the device
  plugin alone is the smaller dependency. The DRA driver still fails on GB10
  (`kubernetes-sigs/dra-driver-nvidia-gpu#1073`); not used.
- K3s v1.36.8+k3s1 (2026-12-16; the previous minor with many patch releases, preferred over
  v1.37.4): ARM64 binary and offline images, SHA-256 checked against the release's
  `sha256sum-arm64.txt` and GitHub's asset digests. Its `install.sh` (the `curl | sh` path) was
  read and not used; its unit file, kill-all and uninstall steps were adapted.

## Owner decision (2026-12-22)

"Install K3s, locked down": the owner runs one reviewed `sudo` script; pinned files only; the
API for this machine only; nothing optional; pods with no network or DNS unless MCP-PEL allows
it; an uninstall script; then the same tests in both modes.

## Decision

### The install (`deploy/k3s/`, run by the owner: `sudo deploy/k3s/install.sh`)

- **Nothing is downloaded by the installer.** The binary, K3s's offline images and MCP-PEL's two
  images (its pinned Ollama, NVIDIA's device plugin v0.20.2 by digest, both saved from Docker as
  `mcp-pel.local/…`) are staged in `~/.local/share/mcp-pel/k3s/v1.36.8+k3s1/`. The installer
  copies them to a root-only directory first and checks the copies against
  `deploy/k3s/files.sha256`, so a file swapped after the check cannot be installed.
- **Nothing optional runs** (`config.yaml`): no traefik, service load balancer, metrics server,
  CoreDNS, local-path storage, Helm controller or cloud controller. flannel uses `host-gw`, so no
  VXLAN socket is open. Secrets are encrypted at rest. The API audit log records metadata only,
  never Secret contents.
- **Nothing is pulled**: `disable-default-registry-endpoint` plus a mirror for every registry
  that points at a dead address. Images exist only if the owner's install imported them.
- **Not enabled at boot.** Orchestrated mode is started on purpose (`sudo systemctl start k3s`).
- **Host firewall guard** (`guard.nft`, systemd unit `mcp-pel-k3s-guard`, required by K3s's
  unit): a separate nftables table whose drops are final whatever K3s, Docker or Tailscale add,
  and whose accepts decide nothing.
  - K3s's ports (6443, 6444, 10010, 10248–10259; VXLAN and WireGuard ports in case) answer
    loopback only.
  - Pods never open a connection to the host.
  - Pods reach nothing beyond their bridge, and nothing outside reaches into one.
  - No packet from another interface reaches 127.0.0.0/8.
  A loopback-only API bind was not used: Kubernetes refuses loopback addresses as the API
  endpoint.
- **Lockdown manifests** (`deploy/k3s/manifests/`):
  - **Namespace `mcp-pel`** with a quota: 8 pods, 4 GPU shares, 110 GiB of memory, no Services.
  - **ValidatingAdmissionPolicy `mcp-pel-pods`** (`failurePolicy: Fail`, Deny). It applies to
    every pod, whoever creates it, and requires:
    - no host network, PID or IPC namespace;
    - no API token in the pod, a dead resolver (`dnsPolicy: None`, 127.0.0.1) and no service
      links;
    - no ephemeral containers or host aliases;
    - the default or `nvidia` runtime only;
    - the RuntimeDefault seccomp profile, and a non-root user and group;
    - containers that are unprivileged, cannot escalate, have a read-only root and drop all
      capabilities, adding none;
    - images from `mcp-pel.local/` with `imagePullPolicy: Never`;
    - host ports only on 127.0.0.1;
    - volumes only of type emptyDir, configMap or a read-only claim.
    Pod Security Admission stays at `privileged` because its built-in levels forbid every host
    port, even 127.0.0.1. It warns and audits at `restricted`.
  - **NetworkPolicy**: everything is denied, in and out. One opening is allowed, from the
    bridge address to pods labelled `org.mcp-pel/host-port`. That is how this machine's
    connections to a 127.0.0.1 host port arrive.
  - **Two identities**, each a long-lived service-account token in an owner-only kubeconfig in
    `~/.config/mcp-pel/k3s/`:
    - `mcp-pel-apps` is the gateway's. It may manage Deployments (with `scale`) and Jobs, and
      read and delete pods in `mcp-pel`. It has no access to Secrets, policies, quotas,
      volumes, Services, `exec`, `portforward`, pod creation or other namespaces.
    - `mcp-pel-observer` is the console's, and only reads.
    The cluster's admin credential stays root-only in `/etc/rancher/k3s/k3s.yaml`.
  - **NVIDIA device plugin v0.20.2**: runtime class `nvidia`, no API token, a dead resolver,
    and time-slicing into 4 shares (`failRequestsGreaterThanOne`). MCP-PEL's own resource ledger,
    not Kubernetes, decides whether a model fits in memory.
  - **The model store as a read-only local PersistentVolume.** It is created by the owner's
    install with a pre-bound claim; the gateway's identity cannot create volumes.

### MCP-PEL

- **`PEL_ORCHESTRATOR=standalone|k3s`** (default standalone). In `k3s` mode, an application with
  a reviewed K3s profile runs as a Deployment; the others keep their Docker profile, and the views
  say where each one runs. Ollama, vLLM (Qwen4) and ComfyUI have reviewed profiles
  (`deploy/k3s/apps/`, amended 2026-12-23: all three ran as Deployments on the GB10 after the
  owner's installer re-run).
- **Same interface.** A K3s profile has the same `start | stop | status` verbs and the same
  127.0.0.1 port as the Docker profile, so the adapter, the lifecycle manager (leases,
  reservations, idle reaping, crash recovery), the durable jobs and the policies are unchanged.
  This is the "same lifecycle and job interfaces" of the roadmap.
- **Fail closed.** In `k3s` mode the gateway refuses to start if the credential is missing or not
  owner-only, or if K3s is not ready. It never falls back to Docker on its own.
- **One job lifecycle.** Job workers stay gateway threads in both modes; there is no second
  queue and no worker pod. "Workers" in actions 83–88 and 90 are these job workers.
- **Operator actions 81–90**, console only (admin authority, ADR-0018):
  - **Views**, read only through `pel_core.orchestration.view`:
    - 81 `/api/v1/orchestrator`: mode, Docker, K3s version and readiness, where each
      application runs;
    - 82 `…/nodes`;
    - 83 `…/workers` and `…/workers/{name}`;
    - 85 `…/containers`;
    - 86 `…/containers/{name}`;
    - 89 `…/workloads`;
    - 90 `…/metrics`: per worker, per pool over the last hour, per container from `docker stats`.
      K3s pod metrics read "unavailable": the metrics server is off.
    The views list MCP-PEL's own containers only (`mcp-pel-*`, the `mcp-pel` namespace). They
    never show environment, arguments, mounts or logs.
  - **Requests**: 84 `scale_workers/{pool}/{n}`, 87 `restart_worker/{name}` and
    88 `drain_worker/{name}`. They are recorded in `pel.operator_commands` (migration 0020) and
    carried out by the gateway's `CommandRunner` through `WorkerControl`, between jobs:
    - a running job is never cut short;
    - the pool file's worker count is the ceiling;
    - a restart rebuilds the worker and ends a drain.
  - Worker states are published to `pel.worker_status`. Only the gateway writes there; the
    console reads.

## As built and verified (2026-12-22)

- **Install:** the owner ran `install.sh`. The node was Ready within seconds, showing
  `nvidia.com/gpu: 4`, and K3s registered the `nvidia` runtime class by itself. Kubeconfigs are
  mode 600 in a 700 directory.
- **First-install finding:** kube-proxy turned on `net.ipv4.conf.all.route_localnet` (for
  NodePorts on 127.0.0.1). Fixed in three places:
  - `iptables-localhost-nodeports=false`;
  - the unit resets the value to 0 on every start;
  - the guard drops outside packets addressed to 127.0.0.0/8.
  The port mapper still turns `route_localnet` on for the pod bridge `cni0` alone. That is
  safe because the guard drops every new connection from `cni0`.
- **Device test `tests/services/test_e6_k3s_device.py`** (`make k3s-verify`; no sudo):
  - the node is Ready, arm64, kubelet v1.36.8+k3s1, with 4 GPU shares;
  - a pod running `nvidia-smi -L` sees the NVIDIA GB10;
  - each identity is allowed only its own verbs;
  - 15 escape attempts are refused by the API server, each with the policy's reason: host
    network or PID, an API token, no DNS lockdown, root, privileged, NET_RAW, a writable root, a
    remote image, a pull policy, hostPath, a writable claim, a host port on all addresses, another
    runtime, an unconfined seccomp profile;
  - a locked-down pod reaches none of: 1.1.1.1:443, 8.8.8.8:53, the LAN router, the Spark's
    LAN address (22, 6443, 10250), the bridge (6443, 22), the Kubernetes service, the tailnet
    address (443, 8443), Docker's bridge, DNS;
  - Ollama as a Deployment came up in 4.3 s, served exactly the pinned model digests on
    127.0.0.1:11435, and was closed on the LAN address.
- **Same suites in both modes:** `PEL_ORCHESTRATOR=k3s` runs the P4 generate-text and E7
  forecast device suites against the K3s Ollama (results in `docs/BENCHMARKS.md`, "Final
  stabilization").
- **Tests:**
  - `tests/unit/test_e6_orchestration.py` (17): profiles, worker controls, the fixed-argument
    reader, the views' filtering, the static lockdown of the deploy files;
  - `tests/services/test_e6_orchestration.py` (3):
    - a drained pool holds its job queued and scaling back runs it;
    - the console's role can ask but never write worker state;
    - views and requests are for operators only;
  - a browser test for the Orchestration tab.

## Consequences

- MCP-PEL has a second, optional runtime. Its attack surface:
  - a root daemon (not enabled at boot);
  - `br_netfilter` loaded, which Docker supports;
  - a second containerd for MCP-PEL's own pods only;
  - two long-lived namespace tokens in owner-only files.
  Rotating the tokens means re-running the installer.
- Kubernetes sees only its own GPU shares, not Docker's or EchoMind's GPU use. Admission to the
  GPU stays with MCP-PEL's resource ledger in both modes.
- Each K3s application profile is a reviewed change that needs its image imported by the owner.
  vLLM (Qwen4) and ComfyUI followed Ollama (amended 2026-12-23, device run after the installer
  re-run).
- Undo: `sudo deploy/k3s/uninstall.sh`. It is K3s's own clean-up, minus the line that would
  reset Tailscale's advertised routes; the staged files stay in place.

## Correction (2026-12-31)

The K3s ComfyUI profile makes images only. Installing the video model files had stopped it from starting, because the pod
did not hold them. `generate_video` is not offered in K3s mode. Not yet run again on the cluster.
