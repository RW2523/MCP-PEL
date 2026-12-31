# NVIDIA NOCA: plan (mandatory, not installed)

Status (2026-12-29): **step N1 is built** with a simulated target ([ADR-0048](ADR/0048-computer-automation-contract.md)); N2 to N5
wait for the owner. NOCA itself is not downloaded or installed, and no real computer is controlled. NOCA stays a
mandatory requirement (`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 9, phase W4).

Sources read: the NOCA README, v0.0.2 release page, and the overview, requirements, inference,
controller deployment, tasks, CLI, installation and signed-agent pages of docs.nvidia.com/noca (24 and
27 December 2026). Not read yet: the per-controller pages, "Target machines", diagnostics, credentials,
and the issues beyond their titles.

**2026-12-30: the owner chose the VM on the Spark** (decision 1). **The NOCA download is on hold:** the browser and
terminal controllers of v0.0.2 can treat a protected request as public documentation and answer it without a token.
The fix ([NOCA pull request 238](https://github.com/NVIDIA/NOCA/pull/238)) was merged on 30 December and is in no
release yet (checked 2026-12-31: the newest is v0.0.2). Install only a release that contains it. The controller's token is a layer we rely on, not the only one.

VM, checked read-only: `/dev/kvm` exists but this user is not in the `kvm` group; no VM software is installed. Plan:
QEMU as an ordinary user process with user-mode networking, `restrict=on` and forwarded loopback ports only, so no
bridge, no libvirt and no firewall change. Needs the owner's `sudo` for 15 Ubuntu packages (20 MB) and the group.

## What is known

| Question | Answer from the documentation |
|---|---|
| Newest release | v0.0.2 (23 December 2026). It calls itself an experimental toolkit for researchers |
| ARM64 | The command-line tool, the agent image and the **Linux ARM64 controllers** are published. DGX Spark or GB10 is not mentioned anywhere we read |
| Target | A separate machine or VM with an X11 desktop; or the operator's own machine, which is **not isolated** and is ruled out here |
| Spark as operator with a Linux target | The managed set-up **cannot complete** ("a Linux operator's protected VM store cannot complete managed controller deployment to a Linux target"). The documented way is stand-alone controllers with our own TLS and token files |
| VM on ARM64 | Multipass with Ubuntu 24.04; whether the guest works on ARM64 is **not stated** |
| Controllers | HTTPS with a bearer token; they listen on **all interfaces** by default, so the target needs a firewall |
| Model | Must take screenshots and call tools. A `local` provider accepts our own address; Qwen4 35B A3B has recommended settings. vLLM and Ollama are not named |
| Approvals | On by default, answered per request id from the command line; no webhook or HTTP API is documented. `--approve-tools` approves a whole task in advance and will not be used |
| Control | Start, follow (`task events --after`), stop and JSON output from the command line; stopping undoes nothing |
| OpenShell | Exactly v0.1.4. MCP-PEL runs v0.1.12 |
| Leaves the machine | Downloads from GitHub, ghcr.io and nvcr.io, and signature checks, even with `--pull-policy never`. Telemetry is not mentioned either way |

On this Spark (checked read-only): Docker and `/dev/kvm` are present; Multipass and Cosign are not.

## Blockers

1. **A NOCA release with the sign-in fix** (see above).
2. **A target.** It must be isolated from the Spark, EchoMind and your own Mac and phone.
3. **A vision model that also calls tools, locally.** Our Qwen4 on vLLM runs text-only (its vision part needs
   driver R595). Qwen4 on Ollama sees images; whether it satisfies NOCA's tool calls is untested, and testing
   needs the GPU (cooling check).
4. **OpenShell versions.** v0.1.4 beside our v0.1.12 needs separate folders, ports and state, or NOCA's agent
   run inside MCP-PEL's own OpenShell, which is unsupported upstream.

## Proposed design

MCP-PEL planner or person → gateway (Cedar, scopes) → a durable job in an `automation` pool, one at a
time → NOCA adapter in a confined step → NOCA agent in its sandbox → **stand-alone controllers on the
registered target** → checked result.

- **Targets are reviewed files** (`automation/targets/<id>.toml`): address, certificate fingerprint, allowed
  controllers, allowed sites and folders. A caller names a target id, never an address.
- **Start with the browser controller only**, on synthetic pages served to the target; then the desktop; the
  terminal last, or never.
- **Two layers of approval.** Starting a task needs an approval bound to its exact text and target. Every
  consequential action (submit, send, delete, download, upload) stops for its own approval in the console;
  the adapter answers NOCA's request only from that record. Approvals stay off the phone.
- **Screenshots are private files** at L2, opened in the managed viewer only, deleted with the session. Text read
  from a page is untrusted content and never becomes an instruction or a policy decision.
- **Models:** only MCP-PEL's own loopback models, through a grant-checked local route. No cloud provider is
  configured, and the target has no route to the internet unless a site is on its list.
- **Limits:** a time limit, a step limit, one session at a time, stop from the workspace, the console or the
  emergency stop, and the target reset after each session.
- **Tools:** `execute_browser_task`, `execute_computer_task`, `stop_computer_session`; status and results
  through the existing job tools.

## Steps

| Step | Needs | GPU |
|---|---|---|
| N1 Contract, target files, policies, approvals and a **synthetic controller** written here; the workspace screen | **done** 2026-12-29 (ADR-0048) | no |
| N2 Pinned downloads with checksums (command-line tool, ARM64 controllers, agent image, OpenShell v0.1.4). Then show that **every** NOCA action reaches our contract, not only those NOCA calls consequential | your approval of each download | no |
| N3 The target with its firewall, a least-privilege user and our TLS certificates. A browser task becomes an *external effect*, which today only notifications may be | your choice below; a VM needs `sudo` | no |
| N4 Local vision model with tool calls, measured | cooling check | yes |
| N5 End-to-end browser and desktop tasks on synthetic pages, escape and injection tests, the validation report | N1–N4 | yes |

## Your decisions

1. **Which target?**
   - *A VM on the Spark* (recommended): isolated by KVM, always available. Needs a `sudo` install, memory and disk,
     and a first check that an ARM64 desktop guest works, which NOCA's documentation does not promise.
   - *A separate computer* that holds nothing of yours: the clearest isolation, and it needs hardware.
2. **May NOCA's OpenShell v0.1.4 be installed beside v0.1.12**, in its own folder and on its own ports?
3. **May the pinned NOCA v0.0.2 files be downloaded?** I will list each file, size and checksum first.
