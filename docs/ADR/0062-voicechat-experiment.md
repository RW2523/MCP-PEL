# ADR-0062: NVIDIA VoiceChat 11B as an isolated experiment

- Status: accepted as an experiment (2027-01-01). The owner approved the downloads and the build the same day ("Yes, download and
  build"). Nothing is measured here yet
- Requirement: [VOICE_UPGRADE_REQUIREMENTS.md](../VOICE_UPGRADE_REQUIREMENTS.md). Owner decision 2027-01-01: "Try VoiceChat alone"
- Related: ADR-0050 (today's voice), ADR-0036 (no model output before its release), ADR-0061 (the main model stays loaded)

## What was read

| Source | Version |
|---|---|
| `nvidia/NVIDIA-NemotronLabs-VoiceChat-11B` (model page, limits) | `443794ea`; the Spark version uses `fb0f94ea` |
| `pipecat-ai/nemotron-voicechat-dgx-spark` (documents, build files, parts of the code) | `587c3e08` |
| `pipecat-ai/NVIDIA-NemotronLabs-VoiceChat-11B-Spark` (converted weights, file list) | `a20c6854` |
| NVIDIA NeMo Speech, branch `nemotron-labs-voicechat` (limits, hardware) | 2027-01-01 |

Figures below are theirs unless marked otherwise. None was measured on this Spark.

## Findings

| Question | Answer |
|---|---|
| Hardware | NVIDIA's own container is for x86-64 with 80 GB. The Pipecat version is made for the GB10; it was tested with driver 580.142, this Spark has 580.159.03 |
| Licence | Model and converted weights OpenMDW-1.1; code Apache-2.0; Nemotron Nano tokenizer files under NVIDIA's open model licence; Pocket TTS CC-BY-4.0; the base image has NVIDIA's own terms |
| Delay | 1.3 to 1.5 s from the end of speech to the first sound (single samples) |
| Memory | 69.9 GiB held by its three GPU programs in one record. With Ollama's 60 GiB that is over MCP-PEL's 105 GiB: **not together with Qwen4** |
| GPU time | about 68 to 70 of every 80 ms, for as long as the session lasts. Other GPU work would make the sound fall behind |
| Tool choice | 56% on NVIDIA's spoken tool test; 82.5% right tool but 42% right inputs on another; 5 of 15 of Pipecat's browser sessions took an unrelated tool |
| Long answers | 20 of 40 long answers lost their last sentences (not fixed) |
| Long talks | trained on at most 2 minutes of sound; NVIDIA says it may turn into gibberish after several turns |
| Full duplex | the Spark version decides the end of a turn outside the model (Silero and Smart Turn). Interrupting works; while typed input is handled the microphone is ignored |

## Decision

1. **An experiment, apart from the product.** No workspace change, no MCP-PEL tool, no microphone, no private data and nobody's
   account. Input is synthetic speech from the voices already installed. Today's voice stays the only one offered.
2. **It runs alone.** Ollama, ComfyUI and the planner are stopped for the test and started again afterwards.
3. **Nothing of theirs runs on the host.** Their launcher, host environment, browser page and tunnel are not used. The reviewed
   build files are used for the image; their start command is not, because it shares the host's IPC, runs as root, and its
   server accepts any connection. Ours follows the other model profiles: no outbound network, loopback only, no
   capabilities, no new privileges, memory and process limits, read-only files, and no speech written to disk.
4. **Exact versions only.** Every model file is checked against its SHA-256 before use. Some Python packages in their build are
   not pinned; the finished image is scanned and pinned by its digest.
5. **Short and watched.** One test at a time, from below 55 °C, stopped at 80 °C. No sustained run before the cooling gate (B0).
6. **If it is ever connected**, it may only ask; it never decides. Spoken figures can be wrong, so an approved figure is shown on the
   screen from the gateway's own answer. The model's own speech cannot be checked before it is heard, which ADR-0036 does not
   allow today: that needs its own decision by the owner.

## Downloads (approved by the owner, 2027-01-01)

Exact files and fingerprints: `deploy/model-profiles/voicechat-models.lock.json`; `tools/voicechat_files.py check` verifies them.

| What | Size |
|---|---|
| NVIDIA's model, one file (`d553750c2943…`) | 44.4 GB |
| Converted weights for the Spark, without the calibration recordings | 15.3 GB |
| Nano tokenizer files, English Pocket TTS voice | below 0.5 GB |
| NVIDIA PyTorch 25.12 base image, ARM64 (`a086b7d1…`) | 9.6 GB |
| Packages and source code to build the image | several GB, not listed exactly upstream |

## Test and pass marks

The same synthetic sentences go to today's voice and to VoiceChat.

| Test | To go on |
|---|---|
| Starts with our limits, no network | yes |
| Memory | at most 72 GiB |
| 20 short turns: end of speech to first sound | median 1.5 s, slowest 1 in 20 at most 2.5 s |
| Interrupting 10 times | silent within 0.5 s, every time |
| 20 requests with five made-up tools | at least 18 right, none invented |
| 10 long answers | at most 1 cut short |
| 60 seconds of talk without a pause | below 80 °C, no growing delay |

If it fails, the files are removed and today's voice is improved instead: models kept loaded, listening without buttons,
interrupting by speaking.
