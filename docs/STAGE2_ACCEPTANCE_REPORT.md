# Stage 2 acceptance report

Date: 2026-12-27. Branch `stage2-f1` (on GitHub). Reference machine: NVIDIA DGX Spark (GB10, ARM64). Synthetic
data only. "Works" is used only with its evidence; the words mock-, service-, browser-tested and
hardware-verified are defined in [CAPABILITY_INVENTORY.md](CAPABILITY_INVENTORY.md).

## 1. Verdict

**Stage 2 is not complete, and is not accepted as complete.** Everything that can be built without the GPU
or an owner decision is built and tested. One mandatory part is still missing: NOCA.
Speech and voice were built on 2026-12-30; video analysis and calls to private applications on 2026-12-31. Video at 720p has never finished with the real model, because long GPU work is
paused: the Spark froze three times under load and still runs hot (measured 2026-12-29).

What exists is a working private workspace, application API and knowledge graph on one policy-checked path.
It is **not ready for real private data**: the disk is not encrypted and no independent review has been done.

## 2. State by phase

| Phase | Built | Strongest evidence | Open |
|---|---|---|---|
| Stage 1 (ADR-0032) | yes | hardware-verified on `276ae08` | none: Mac check passed and tagged `v0.3.0` on `85fdb02` (2026-12-30) |
| F1 essentials, emergency stop, documents | yes | hardware-verified where a model is used | JPEG scans and scanned PDFs ([ADR-0049](ADR/0049-jpeg-scans-and-scanned-pdfs.md)): hardware-verified on clean synthetic pages (2026-12-29) |
| F2 TensorRT-LLM | yes | hardware-verified, measured | cannot serve Qwen4 or Qwen3.6 (upstream) |
| W1, W2 workspace, conversations | yes | browser-tested; chat hardware-verified | real devices |
| W3 graph and GraphRAG | yes | hardware-verified, again after relations needed evidence (2026-12-29) | PEL-Bench scoring |
| W3 video | text to video and video from a picture, 480p | hardware-verified up to 5 s with heat pauses (2026-12-31, [ADR-0053](ADR/0053-heat-pacing.md)) | 720p: no run has finished |
| W4 automation screen | yes | browser-tested | – |
| W4 NOCA | step N1 only (2026-12-29) | rules, approvals and screen service- and browser-tested with a **simulated** target ([ADR-0048](ADR/0048-computer-automation-contract.md)) | NOCA itself: owner decisions, then the GPU |
| W5 mobile and live | yes; microphone since 2026-12-30 ([ADR-0050](ADR/0050-speech-and-voice.md)) | browser-tested, fake camera and microphone; live vision itself hardware-verified in E4 | real phones |
| W6 validation | yes, on the Spark | browser- and service-tested ([report](W6_WORKSPACE_VALIDATION.md)) | Safari, real Mac, iPhone, Android |
| Application API AP1–AP4 | all but automation and voice routes | service-tested against its published schemas; browser-tested with a sample application | real models; the tailnet (owner) |
| D1 SDK, importer, bridge, preview, cache | yes | service- and mock-tested with synthetic servers and files | third-party servers (owner); device certification (GPU) |
| A1 | `generate_structured_output`; speech and voice; recorded video; `invoke_private_api` (2026-12-31) | the first three hardware-verified on a few synthetic examples; private applications service-tested with a made-up one | the newest voice features heard from a Mac; longer real films; a real application (owner) |
| Parts found missing on 2026-12-31 (ADR-0054 to ADR-0058) | collections, summaries and comparisons, four ways of searching, extended Auto planner (off), Structured output screen, graph deletion, coder test output | service- and browser-tested with a **scripted** model; keyword and graph search measured | the real model for all of it: PEL-Bench of the extended planner, vector and hybrid quality (GPU) |
| R1 | documents | – | device checks, GPU runs, final validation on one revision |

## 3. Mandatory requirements

| Requirement | State |
|---|---|
| TensorRT-LLM | **met** |
| Knowledge graph and GraphRAG | **met in function**; re-verified on the hardware after ADR-0046 (2026-12-29), one short text |
| Video generation | **partly met**: text to video at 480p |
| NVIDIA NOCA | **not met**: the rules around it are built (N1); NOCA is not installed |
| Speech and voice | **partly met** (2026-12-30): files and turn-based conversation, real models on the Spark; since 2026-12-31 answers in parts, words while talking and spoken notices. Full duplex judged not feasible with this design |
| Video analysis | **met in function** (2026-12-31, ADR-0051): one short made-up film with the real model |

None is dropped or deferred.

## 4. Test results

Latest, 2026-12-31, the commit that adds ADR-0054 to ADR-0058 (details: [STATUS.md](STATUS.md)):

| Suite | Result | Notes |
|---|---|---|
| Offline, this Spark | 2,345 passed | |
| Database and sign-in | 574 passed | scripted models |
| Browser | 65 passed | Chromium, headless; scripted models |
| Hardware | **blocked** until the cooling is solved | nothing of ADR-0054 to ADR-0058 has run with a real model |

Earlier, 2026-12-27:


| Suite | Result | Notes |
|---|---|---|
| Offline, this Spark | 1,891 passed | on `dd3bfd4` |
| Offline, GitHub ARM64 | 1,887 passed, 4 skipped | on `dd3bfd4`, a clean machine; skipped: no `pdftotext` and no local MCP-PEL files there |
| Offline, GitHub x86 | 1,830 passed, 61 skipped | confined steps exist for ARM64 only and refuse to run elsewhere, so their tests skip |
| Database and sign-in | 500 passed | real PostgreSQL, Keycloak, Qdrant, Cedar; scripted models |
| Browser | 35 passed | Chromium, headless; scripted models |
| Types, lint, generated documents, secrets | clean | |
| Hardware (`make spark-smoke`, `make k3s-verify`) | **not run in this round** | last full run 2026-12-24 on `276ae08`: 72 and 11 passed. Later device tests ran one by one for F1, F2, W2, graph and video |

Every suite above ran on `dd3bfd4`. Only documents changed after it.

## 5. What this round changed

- **AP4**: the API's reference is generated from the server's own route table, and every operation's real answer is
  checked against it. The sample application signs a person in and runs until it is revoked.
- **Graph relations need a sentence that states them.** Before, two names in the same text were enough. Contradictions,
  cut-off results and an owner-only export were added.
- **`generate_structured_output`.**
- **Guides** for workspace users, for connecting a Mac or phone, and for developers; the inventory with evidence.

Problems found and fixed on the way:

| Found | Fixed |
|---|---|
| Conversation routes ignored an idempotency key and unknown query parameters, against the API's own rule | honoured or refused |
| The roadmap said video from an image was verified on the hardware; its run never finished | corrected |
| Browser tests could start before their test data was ready | the harness signals later |
| `SECURITY.md` called the repository private | corrected; the owner still has to switch on private reporting |
| A confined model step failed on a machine whose Python keeps web certificates in `/etc/ssl` (first seen on GitHub's ARM64 machine; this Spark was not affected) | one client for local applications that loads none; confinement unchanged |
| A proxy setting in the environment would have applied to calls to the models and Qdrant | ignored |

## 6. Security

The rules did not change: default deny, one authorization path, closed schemas, release guard and ledger, signed
receipts, confined steps, no cloud model. New controls and their tests: [SECURITY_TESTS.md](SECURITY_TESTS.md).

Known weak points, all in [LIMITATIONS.md](LIMITATIONS.md): no disk encryption (R37); no independent review; unfixed
findings in third-party images (R58); English-only checks for denials in graphs; other accounts on the Spark are
trusted.

## 7. What is needed to finish

**Replaced on 2026-12-31 by [FINAL_ACCEPTANCE_CHECKLIST.md](FINAL_ACCEPTANCE_CHECKLIST.md).** The text below is kept as history.

**From the owner**

1. The cooling check. It blocks most of what follows.
2. Done 2026-12-30: the Mac check, and the `v0.3.0` tag on `85fdb02`.
3. Phone and Mac checks: the table at the end of [CONNECTING.md](CONNECTING.md).
4. NOCA: which target, and approval of its downloads ([NOCA_PLAN.md](NOCA_PLAN.md)).
5. Done 2026-12-30: the three speech downloads.
6. Disk encryption, an independent security review, image refreshes, the K3s reboot check, the calendar link.

**Done 2026-12-29:** short, watched GPU runs (scans, structured output, the graph, embeddings), also the first
real model calls through the new client for local applications.

**When the Spark stays cool under load, in this order:** the full device suite; graph and structured-output quality
on more text; 720p.

**Final acceptance** needs every suite on one revision in Docker and K3s, the device checks, and either NOCA and
video analysis built, or the owner's decision to change those requirements.
