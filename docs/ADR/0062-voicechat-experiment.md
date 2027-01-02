# ADR-0062: NVIDIA VoiceChat 11B as an isolated experiment

- Status: accepted as an experiment (2027-01-01), **tested on this Spark 2027-01-01/02: it does not pass** (see Result). The
  owner approved the downloads, the build and, later, 5.5 GB of newer weights. Not connected to MCP-PEL
- Requirement: [VOICE_UPGRADE_REQUIREMENTS.md](../VOICE_UPGRADE_REQUIREMENTS.md). Owner decision 2027-01-01: "Try VoiceChat alone"
- Related: ADR-0050 (today's voice), ADR-0036 (no model output before its release), ADR-0061 (the main model stays loaded)

## What was read

| Source | Version |
|---|---|
| `nvidia/NVIDIA-NemotronLabs-VoiceChat-11B` (model page, limits) | `443794ea`; the Spark version uses `fb0f94ea` |
| `pipecat-ai/nemotron-voicechat-dgx-spark` (documents, build files, parts of the code) | `587c3e08` |
| `pipecat-ai/NVIDIA-NemotronLabs-VoiceChat-11B-Spark` (converted weights, file list) | `a20c6854` |
| NVIDIA NeMo Speech, branch `nemotron-labs-voicechat` (limits, hardware) | 2027-01-01 |

Figures in this table are theirs. Ours are under Result.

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
| Newer converted weights, production candidate 3 (`fdf70edf`), only the files that differ | 5.5 GB |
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

## Result (this Spark, 2027-01-01 to 02, synthetic speech only)

Newer weights (`release-fhw8`), the reviewed profile. Each test is one run; a talk starts below 57 °C and stops at 80 °C.

| Test | Pass mark | Measured | |
|---|---|---|---|
| Starts with our limits, no network | yes | yes, ready after 3 to 5 minutes | pass |
| First sound, 20 short questions | median 1.5 s | median 1.08 s, slowest 1.42 s | pass |
| Interrupted 10 times | quiet within 0.5 s, every time | 7 of 10; the others 0.55 to 0.57 s. New question answered 10 of 10 | **miss** |
| 20 requests with five made-up tools | 18 right | **10 right**, none invented. First sound after a tool call: 7.1 to 9.6 s | **fail** |
| 10 long answers | 1 cut short | 1 cut short | pass |
| Talk without a pause | below 80 °C, no growing delay | 75.8 °C, but the first sound grew from 0.9 to 2.1 s | **fail** |

- "First sound" counts from the end of the spoken question to the first audible sound, with 240 ms for noticing the end.
- The 20 questions ran with the decoder on cores 5 and 6 (78 °C), before the last two settings below. They were not repeated.
- **Tools.** In the ten wrong cases it asked back, or said it would do something and did not call the tool. A tool call is slow
  because the request and the tool's answer pass through the model one piece at a time, about 3 s each.
- **Answers.** It said 12 plus 30 is 15, and gave a fact about octopuses when asked about penguins.
- **Speed or heat, not both.** One step has to take less than 80 ms:

| Main program on | Step while speaking (median) | Delay | Heat |
|---|---|---|---|
| the slower processors (chosen) | 82 ms | grows | 76 °C in the minute test |
| the fast processors | 74 to 75 ms | stays at 0.9 to 1.0 s | 80 °C after about 40 s |

- The first weights (`release`) needed 85 ms, and the first sound rose to 2.5 s within five questions.
- Two settings keep it cooler without touching their code: the sound decoder uses one fast core from each group, and
  `GOMP_SPINCOUNT` stops a core from spinning between frames.
- All cores run under the `performance` governor, always at full speed. Another governor might lower the heat. That is a system
  change for the owner, and it was not tried.

**Outcome.** Three marks are missed, one of them clearly, so VoiceChat is not connected. Today's voice stays. By addition (2.4 s to
write down, 1.1 to 1.5 s for the model, 3.5 s to speak) it needs about 7 s to the first sound, so it is the slower one; its answers
and tool choices come from Qwen4. Removing the files and the image waits for the owner.
