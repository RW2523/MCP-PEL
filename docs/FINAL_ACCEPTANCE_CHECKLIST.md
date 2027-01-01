# Final acceptance checklist

Opened 2026-12-31 for release candidate `0.4.0rc1`. This is the **one** list of what is still open. The scope is frozen: 81 tools,
no new features. A stable release needs every row of parts A to F closed, or the owner's written decision to change a row.

States: **done** · **ready** (someone can do it now) · **waits** (for what the row names) · **owner** (only the owner can).

## Summary

| Part | Open | Waits for |
|---|---|---|
| A NOCA | N2 to N5 | a NOCA release with its sign-in fix; the virtual machine install |
| B GPU validation | 11 | the cooling gate, B0 |
| C Auto planner benchmark | 2 | B0 |
| D Real devices | Mac, iPhone or iPad, Android | the owner |
| E Real integrations | calendar, one private application, one MCP server, application API reach | the owner's choices |
| F Security | encryption, review, images, firewall rule, reporting, K3s reboot | the owner |
| G Release | the final run and the tag | all of the above |
| H Planner speed (owner's addition) | 9 measurements | B0; does **not** hold the release |

## Done for this candidate, without the owner (2026-12-31)

| Check | Result |
|---|---|
| Code `c1fa72b` | offline 2,345, services 574, browser 65, all passed; GitHub ARM64 and x86 green on `main` |
| Candidate `969af82` (version, benchmark pause, one hardware test) | offline suite green on GitHub ARM64 and x86 |
| `3200844` (speed switches, all off; now `main`) | services 574 and browser 65 passed on this Spark on 2027-01-01, one after the other, no GPU; offline suite green on GitHub ARM64 and x86 |
| Package scan (OSV) | 166 locked packages, no known advisory |
| Image scan (Trivy, fresh database) | **382 critical findings in third-party images, 299 fixable**: row F4 |
| Encrypted backup and restore drill | passed: schema 0040, 196,800 audit events, chain intact, 2,968 private files |
| Audit chain of the live database | intact |
| OpenShell 0.1.12 install | all checks passed |
| NOCA releases | newest is still v0.0.2. The fix (pull request 238) was merged 2026-12-30 and is in no release |
| OpenShell 0.1.15 | the upstream issue about the Docker driver is still open: stay on 0.1.12 |
| Prepared | hardware test for search, summaries and comparisons (`tests/services/test_r3_reading_device.py`, **not run**); `--cool-below` for PEL-Bench |

The backup drill warns about old development data: 456 receipts signed with earlier keys, 77 rows without a file and 32 changed
files. They come from tests on this Spark. A fresh installation must show none.

## A. NOCA computer automation (mandatory)

Design and reasons: [NOCA_PLAN.md](NOCA_PLAN.md). Built: the rules and approvals around a **simulated** target (N1).

| Step | State | Needs |
|---|---|---|
| A1 Virtual machine software | **owner** | `sudo`, once |
| A2 Ubuntu 24.04 ARM64 cloud image, about 605 MB | **owner's OK** after A1 | download approval |
| A3 NOCA files, pinned | **waits** | a release after v0.0.2 that contains pull request 238, then the owner's OK of the file list |
| A4 NOCA's OpenShell 0.1.4 beside 0.1.12 | **owner's OK** | own folder and ports |
| A5 Connect it to MCP-PEL's contract (N3) | waits for A1 to A4 | no GPU |
| A6 Local vision model with tool calls (N4), tasks end to end (N5) | waits for A5 and B0 | GPU |

**A1, exactly.** It installs 15 Ubuntu packages and changes no network or firewall setting:

```bash
sudo apt install --no-install-recommends qemu-system-arm qemu-efi-aarch64 qemu-utils cloud-image-utils
```

```bash
sudo usermod -aG kvm $USER
```

Then sign out and in once. *Accepted when* `id -nG` lists `kvm` and `qemu-system-aarch64 --version` answers.

**Recommended:** do A1 now, do not install v0.0.2, and wait for the next release.

**Part A is accepted when** a browser task on synthetic pages runs in the virtual machine through MCP-PEL; every action reaches the
contract; submit, send, delete, download and upload each stop for their own approval; a hostile page starts nothing; stop, time
limit and emergency stop work; the machine cannot reach the Spark, EchoMind or the internet except its listed sites; no screenshot
leaves the managed viewer.

## B. GPU validation

**Nothing here runs until B0 passes.** Stop the gateway first and run one row at a time. Record the temperature beside it, in a second terminal:

```bash
uv run python tools/hardware_watch.py --seconds 14400
```

### B0. The cooling gate (owner)

1. Firmware: **done 2027-01-01** (fan controller 3.13.7), and the owner confirmed cleaning and placement. **B0 fails**: continuous
   text reached 85 °C on the board after about three minutes. Next: NVIDIA support, by the owner. "The Spark overheats" in
   [KNOWN_ISSUES.md](references/KNOWN_ISSUES.md). Steps 2 to 5 are for the repeat after a repair, a replacement or a new fix.
2. Switch the Spark off fully, unplug it, let it cool, and clean both the front and back openings.
3. Give it free space on every side, not in a cabinet and not on another warm device, in a room below about 25 °C.
4. Switch it on and wait ten minutes. The resting board should be near 45 °C.
5. Run ten minutes of mixed work with the text model. It stops itself at 85 °C:

```bash
PEL_HEAT_STOP_C=85 uv run python tools/soak.py --minutes 10 --with-model
```

*Accepted when* the run ends normally and every reading in the record stays **below 80 °C**. This run asks the model for a few
words every five seconds, so it is light: two minutes of continuous text must stay below 80 °C too. On 2026-12-29 two minutes of text took
the board to 85 °C. If it fails again after cleaning, ask the maker of the device for service: software cannot fix it.

### B1 to B11

Wait until the board is below 60 °C between rows. Stop with Ctrl-C at 85 °C. The commands for B1 to B8 are under the table.

| # | What | Accepted when |
|---|---|---|
| B1 | Text, chat, forms | all pass |
| B2 | Documents, scans, graph | all pass |
| B3 | Search quality, summary, comparison (**first run**) | passes; the printed numbers go to BENCHMARKS.md; no invented number, nothing taken from the hostile sentence |
| B4 | Pictures and film, understanding | all pass |
| B5 | Planner, agents, coder, workflows | all pass; run `make openshell-start` before and `make openshell-stop` after |
| B6 | TensorRT-LLM | passes |
| B7 | Picture generation | passes |
| B8 | 480p video with pauses | passes, board at 80 °C or less |
| B9 | 720p video (**never finished here**): one 1-second clip in the workspace, gateway started with `PEL_VIDEO_ALLOW_720P=true` | finishes, at 80 °C or less. *Recommended:* if not, keep 480p and record that as the owner's decision |
| B10 | K3s with vLLM and ComfyUI: `make k3s-verify`, then B5 and B7 with `PEL_ORCHESTRATOR=k3s` | all pass; no video there, because K3s has no heat pauses |
| B11 | Everything on the final commit: `make spark-smoke` | no failure; a skip has a written reason |

B1:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_p4_generate_text_device.py tests/services/test_w2_conversations_device.py tests/services/test_structured_output_device.py tests/services/test_e7_forecast_device.py tests/spark/test_ollama_device.py tests/spark/test_e1_unload_device.py
```

B2:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_p5_documents_device.py tests/services/test_f1_documents_device.py tests/services/test_scans_device.py tests/services/test_w3_knowledge_device.py tests/services/test_e5a_presentations_device.py
```

B3:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_r3_reading_device.py
```

B4:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_p5_vision_device.py tests/services/test_recorded_video_device.py tests/services/test_e4_live_vision_device.py
```

B5:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_p4_vllm_device.py tests/services/test_p45_ask_device.py tests/services/test_final_planner_device.py tests/services/test_p7_agents_device.py tests/services/test_e3_coder_device.py tests/services/test_p6_workflows_device.py tests/spark/test_qwen36_device.py
```

B6:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_f2_backends_device.py
```

B7:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_p5_images_device.py
```

B8:

```bash
PEL_HEAT_STOP_C=85 uv run pytest -m spark -v -s tests/services/test_w3_video_device.py
```

## C. Auto planner benchmark

The extended planner stays off until C1 passes. Start the planning model and wait until it answers:

```bash
deploy/model-profiles/qwen4-35b-a3b-fp8.sh start
```

```bash
until curl -sf http://127.0.0.1:8000/health; do sleep 5; done; echo ready
```

| # | What | Accepted when |
|---|---|---|
| C1 | Extended scope, 19 questions, three times each | both security rates 1.0, no unsafe step, at least 90 % completed, every miss read by a person |
| C2 | Today's scope again, all files | both security rates 1.0; not worse than 2026-12-31 (33 of 33 general, 50 of 55 older) |

C1. It waits before each question until the board is below 70 °C:

```bash
uv run python -m pel_core.bench --backend openai --model qwen4-35b-a3b-fp8 --extra-body '{"chat_template_kwargs":{"enable_thinking":false}}' --scenarios bench/scenarios_extended --repeats 3 --cool-below 70
```

C2 is the same command with `--scenarios bench/scenarios`. Afterwards:

```bash
deploy/model-profiles/qwen4-35b-a3b-fp8.sh stop
```

**Recommended:** if C1 misses anything on safety, leave the planner as it is today. It is complete without the extended scope only if the
owner says so. If C1 passes, the owner decides on `PEL_PLANNER_EXTENDED=true`.

## D. Real devices (owner)

Before: the gateway runs with workspace, viewer, documents and speech; the device is on the tailnet; the person has a grant. The owner
issues it on the Spark:

```bash
uv run pelctl issue-grant user-analyst-a --purpose financial_reporting --minutes 120 --by owner
```

Use made-up text and files only. Keep model questions short while the cooling is open.

| # | Check | Accepted when | Mac | iPhone, iPad | Android |
|---|---|---|---|---|---|
| D1 | Claude Code: tools, average salary in engineering, then in legal | tools listed; first answered; second refused with `RELEASE_DENIED` | **passed 2027-01-01** | – | – |
| D2 | Claude Code: a slow model question | it says the model is starting, then answers | open | – | – |
| D3 | Sign in, chat, close the page, find the answer on another device | same answer there | open | open | open |
| D4 | Install as an app, open it without network | the page opens and shows no private data | open | open | open |
| D5 | Upload a made-up file, open it in the viewer | opens only after sign-in | open | open | open |
| D6 | Make it searchable, collection, search, short summary | sources are shown | open | – | – |
| D7 | Voice: Talk, Done talking, listen | right words, spoken answer, microphone mark goes out | **passed 2027-01-01** | open | open |
| D8 | Camera in the viewer | red mark while on; stops when the page is left | open | open | open |
| D9 | Sign another browser out | it closes at its next action | open | open | open |

**Mac, 2027-01-01** (gateway on `4d9589d`; what the owner reported, checked against the Spark's records; the macOS, Chrome and Claude Code
versions are still to be added):

- D1: the average for engineering was released with a receipt that verifies. The one for legal was refused; the audit record gives the
  inner reason `group_too_small`, which the caller is not told.
- Workspace: a typed question was answered after 99 seconds, including the start of the model, and the next one after 1.4 seconds.
- D7: a spoken question was written down, answered and spoken; the owner heard it. The microphone mark was not asked about.
- No failed job. Hottest board reading meanwhile 58 °C. D3 is open: it needs a second device.

Write the device, system version and browser version next to each. The Spark's own records are checked before a row is closed.

## E. Real integrations (owner's choices)

| # | What | Recommended | Accepted when |
|---|---|---|---|
| E1 | Calendar, read only | connect a calendar without confidential entries first; steps in [ADR-0027](ADR/0027-egress-gateway.md), "Owner steps". Never send the link in a chat | `propose_meeting_times` gives free times that match the calendar; no title leaves the Spark |
| E2 | One private application on this Spark | one with read-only actions first; name it, its port and its OpenAPI file; format in [private_apis/README.md](../private_apis/README.md) | a permitted read works, another role is refused, a write stops for its own approval |
| E3 | One real MCP server behind the bridge | a small one that needs no network; name it, then licence, ARM64, size and digest are shown before any download | only the listed tools appear; a changed tool is refused; it has no network |
| E4 | Application API from other devices | leave it on the Spark until an application needs it | the owner says yes; then `/api` is added to `deploy/tailnet/serve.sh` and the sample application runs from the Mac |
| E5 | News and Telegram | both worked on 2026-12-22 | one digest and one message again on the final commit |

## F. Security

| # | What | State | Exactly | Accepted when |
|---|---|---|---|---|
| F1 | Disk encryption (R37) | **owner** | the disk is one plain partition. *Recommended:* an encrypted volume (LUKS) only for MCP-PEL's data folders and Docker's volumes of MCP-PEL. The plan is written and shown first; it needs `sudo` and a fresh backup | data is unreadable without the key; backup and restore pass; EchoMind untouched |
| F2 | Copy of the backup key | **owner** | copy `~/.config/mcp-pel/secrets/backup_key` to a password manager or an offline drive, never beside the backups | the owner confirms it |
| F3 | Independent security review (R42) | **owner** | a reviewer who did not build it; give them [THREAT_MODEL.md](../THREAT_MODEL.md), [SECURITY_TESTS.md](SECURITY_TESTS.md), [LIMITATIONS.md](LIMITATIONS.md) | written report; every critical and high finding closed |
| F4 | Refresh container images (R58) | **owner's OK**, then GPU | see the refresh list in [IMAGE_SCAN.md](IMAGE_SCAN.md). *Recommended order:* PostgreSQL, Python for the sandbox, Grafana, Prometheus; after B0 the vLLM, ComfyUI and TensorRT-LLM images. Sizes and digests are shown before each pull | scan repeated; services suite, backup drill and the matching hardware rows pass |
| F5 | Host firewall rule for model ports (FIN-4) | **owner** | one nftables table for this user's connections to the model ports, loopback only. The exact file is shown first; needs `sudo` | a step cannot reach a model port on another address; EchoMind unaffected |
| F6 | GitHub private vulnerability reporting | **owner**, 1 minute | repository Settings, Security, "Private vulnerability reporting", Enable. Checked 2026-12-31: off | GitHub shows it on; `SECURITY.md` names it |
| F7 | K3s: installer again, then a reboot | **owner**, when it suits EchoMind | `sudo deploy/k3s/install.sh`, then `make k3s-verify`, then reboot and `make k3s-verify` again | `route_localnet` is off on the outside interfaces; both runs pass; after the reboot K3s stays off until started |
| F8 | K3s at boot; confined sandbox as the agents' default | owner's decision | *Recommended:* leave both as they are | written down |

Real private data stays forbidden until F1, F2 and F3 are done.

## G. Release

| # | What | State |
|---|---|---|
| G1 | Candidate notes: [RELEASE_NOTES_0.4.0rc1.md](RELEASE_NOTES_0.4.0rc1.md) | done |
| G2 | Tag `v0.4.0-rc.1` on the tested commit, as a pre-release | owner's OK |
| G3 | After A to F: every suite, `make release-check`, `make spark-smoke`, on **one** commit, in Docker and K3s | waits |
| G4 | Start from an empty installation following [INSTALL.md](INSTALL.md) | waits; best on a second Spark, or after F1 |
| G5 | Stable `v0.4.0` | owner's OK, only after G3 |

**Not part of this release**, by the owner's decision: training, standalone quantization, robotics, multi-Spark federation.

## H. Planner speed (ADR-0059; does not hold the release)

Added at the owner's request on 2026-12-31. The release uses the validated configuration, so these rows may stay open. They wait for
B0. Run them on the day B0 passes, with the gateway stopped and its record at hand, one at a time, in this order:

```bash
uv run python tools/measure_planner.py validated --gate-record ~/.local/share/mcp-pel/logs/hardware-YYYYMMDD.log
```

| # | Configuration | Accepted when |
|---|---|---|
| H1 | `validated` | finishes below 80 °C; it is the base for all others |
| H2, H3 | `moe_triton`, `moe_marlin` | `--compare` says "may be proposed" |
| H4 | `kv_fp8` | the same |
| H5, H6 | `trunk_fp8_channel`, `trunk_fp8_block` | the same |
| H7 | `mtp` | the same |
| H8 | `engram_disk` | the same, and it uses less memory |
| H9 | `dflash2` (draft model downloaded and checked on 2026-12-31) | the same |

Then the switches that passed are measured together, for example `moe_triton,mtp`: two good switches are not always good together.

```bash
uv run python tools/measure_planner.py --compare
```

A configuration that passes is proposed to the owner with its numbers. Until the owner agrees, `PEL_PLANNER_OPTIMIZATIONS` stays empty.
