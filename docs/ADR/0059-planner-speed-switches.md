# ADR-0059: Optional speed switches for the planner's vLLM server

- Status: accepted (2026-12-31); built and tested **without a GPU**; every switch is off and **none has been measured here**
- Requirements: owner request of 2026-12-31 (inference optimization phase)
- Related: ADR-0012 (planner), ADR-0034 (measured backends), ADR-0041 (result cache), ADR-0053 (heat)

## Context

The planner, Qwen4-35B-A3B-FP8 on vLLM, writes about 35 tokens a second. The repository
`prestonlogan/Qwen4-35B-FP8-Single-DGX-Spark` reports 30 to 80 tokens a second for the same model on the same kind of
machine. The owner asked for its techniques inside MCP-PEL's own adapter, without weakening anything.

## What the audit found

Read at commit `9c486124` (2026-12-29). Nothing from it was installed or run.

| Part | Finding |
|---|---|
| Licences | repository MIT, its vLLM parts Apache-2.0, model and draft model Apache-2.0 |
| Model | revision `4d35041f`; ours is `96ea0a85`. The README and three weight files differ. We keep ours |
| Image | an older vLLM development build. Ours is newer and already contains most of the techniques |
| Runtime patch | rewrites eight vLLM source files at each start, as root. All eight differ in our image, so it would refuse |
| Security settings | host network, listening on every address, root, writable system, `--ipc host`, no memory or process limit, downloads at start, free-form arguments, and a privileged container to empty the page cache |
| Test scripts | one runs code that the model wrote, without isolation |
| Malicious code | none seen in the files read |

Its numbers are its author's own. Its fastest version passed 35 of 38 quality checks and repeated 4 of 8 answers exactly;
the version before passed 36 and repeated 8 of 8. One setting (Marlin with atomic add) broke a tool call. **Faster was not
always as good**, so nothing is taken on trust.

## Decision

1. **The validated profile does not change** and stays the default. A test compares the exact commands.
2. **A second profile**, `tuned-qwen4-35b-a3b-fp8.sh`, has the same image, weights, hash checks, hardening, network and
   limits. It accepts names from a closed list and nothing else:

   | Switch | Changes | Download |
   |---|---|---|
   | `moe_triton`, `moe_marlin` | one kernel for the expert layers | no |
   | `trunk_fp8_channel`, `trunk_fp8_block` | the dense layers become FP8 while loading | no |
   | `kv_fp8` | FP8 instead of NVFP4 for the key/value cache | no |
   | `engram_disk` | the N-gram table is read from the weight files instead of kept in memory | no |
   | `mtp` | two draft tokens from the model's own extra layer | no |
   | `dflash2` | three draft tokens from a small separate model | 0.79 GB, downloaded 2026-12-31 with the owner's OK |

   Two switches for the same thing exclude each other. Prefix caching was already on.
3. **Only the operator chooses**, with `PEL_PLANNER_OPTIMIZATIONS`. No tool, caller or model can. An unknown or contradictory
   name stops the gateway from starting. K3s mode refuses switches: its pod stays as reviewed.
4. **Fallback.** If a tuned server does not start, the adapter starts the validated profile and stays there until the gateway
   restarts. The log says so. This covers a failed start, not a wrong answer: only the benchmark finds those.
5. **The running configuration is checked and recorded.** A tuned server's model path contains its switches, so a server
   with other settings is not healthy. The record of starts names the switches. Results are not reused across
   configurations.
6. **Nothing else moves.** Sign-in, Cedar, grants, the release guard, the confined steps and the memory reservation are the same.
   A switch that saves memory does not lower the reservation before it is measured.
7. **Measured one at a time** with `tools/measure_planner.py`. It refuses to start without a hardware record showing the
   cooling gate passed in the last day, stops the model at 85 °C, and stops if vLLM says a setting had no effect (it only warns).
8. **A rule for the result** (`pel_core.bench.variants.verdict`): both security rates exactly 1.0; tool accuracy, task
   completion, valid output and answer quality at most 0.015 lower than the validated configuration; always below 80 °C; and faster on
   plans. Passing only allows a proposal. The owner decides.

## Not adopted

- The patch of vLLM's source files, and what exists only through it: the FP8 and the shortened draft output layer, FP8 on the
  hyper-connection layers, and the FP8 output layer together with an FP8 trunk. This gives up part of the reported gain.
- Its image, its security settings, its 262K context, `VLLM_MARLIN_USE_ATOMIC_ADD`, and its list of disabled kernels: the
  names changed, so in our image the list would silently do nothing.

## Consequences

- Draft tokens in vLLM do not guarantee the same text as without them, even at temperature 0. Hence the full PEL-Bench.
- Two profiles must stay equal apart from the switches. The comparison test fails otherwise.
- A new image can rename a setting. Check the arguments again after each refresh.

## Verification

`tests/unit/test_vllm_switches.py`, `tests/unit/test_planner_variants.py`. The arguments of every switch were also parsed by the
pinned image's own code, without a GPU or network. That shows the names are right, not that the server starts or is faster.
