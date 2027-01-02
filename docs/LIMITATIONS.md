# Known limitations (updated 2026-12-31)

What MCP-PEL does not do, or does not yet prove. The threat model's own limits are in
[THREAT_MODEL.md](../THREAT_MODEL.md); open test cases are in
[SECURITY_TESTS.md](SECURITY_TESTS.md); operational problems are in
[references/KNOWN_ISSUES.md](references/KNOWN_ISSUES.md).

## Not yet done

- ~~**No real MCP host has been tested.**~~ Done: Tailscale HTTPS (P2.8) is on, and the Mac test
  (A12) passed on 2026-12-21 with Claude Code over Tailscale (acceptance report section 11).
- **No independent security review.** The blueprint requires one before any sensitive use.
- **Synthetic data only.** Nothing has been run on real private data, by design.
- **Simulated only:** browser tasks (`PEL_ENABLE_AUTOMATION`) run on a made-up site with a scripted agent, no AI model
  and no browser. They prove the rules and approvals, not NOCA (ADR-0048).
- **Not built yet:** NOCA computer automation itself ([NOCA_PLAN.md](NOCA_PLAN.md)). It stays mandatory.
- **Recorded video (ADR-0051):** the model looks at a few still pictures, not at movement, and hears no sound. Run with the
  real model on one 8-second made-up film. MP4 only.
- **Private applications (ADR-0052):** tested with a made-up application only; none is registered. Applications on this
  computer only, never another address.
- **Generated video:** 480p sizes (832x480 and 640x640 were run), up to 5 seconds, one at a time; a 5-second clip takes about 9 minutes, most of it
  waiting for the board to cool (ADR-0053). The model is made for 720p, which stays off. Movement is often weak: a
  picture brought to life may hardly move. K3s mode has no heat pauses, and video there was never run.
- **Other long GPU work is paused**: the Spark froze three times under load, and on 2026-12-29 two minutes of text still took the board to
  85 °C. Structured output and the graph tools have run with the real model on a few short synthetic texts only.
  Training, quantization pipelines, Isaac Sim and multi-Spark stay deferred by the owner. NVFP4
  model variants were not approved (step C).
- **Documents (F1, ADR-0049):** JPEG scans and scanned PDF pages are read by the real model on clean synthetic
  pages; handwriting, poor photos and long scans are untested. At most 10 pages without text are read per PDF; the rest are counted as unread. Text from a
  scan is model-read and may be wrong. Scanned pages cannot be searched or used in a graph.
- **Speech and voice (ADR-0050):** one turn at a time; answers are read in parts, but words shown while you talk are a repeated first reading, and there is no full duplex. Tested with
  synthetic voices, and once by the owner from a Mac; not with noise, several speakers or a phone. Speaking a long
  answer takes time to prepare (about 15 s for 870 characters). It can mishear
  names and numbers. Speaking is English only. Spoken words reach what a chat message reaches, nothing more.
- **TensorRT-LLM (F2):** serves one model, Qwen3-8B FP8 (7 of 12 exact answers on the fixed
  suite against Qwen4's 11). TensorRT-LLM 1.3.0rc13 cannot serve the Qwen4 or Qwen3.6 models, so
  the planner stays on vLLM. `generate_text`'s `speed` preference follows measurements and mostly
  picks Qwen4 on Ollama; answers are returned whole to an MCP host or application. Only the workspace's chat shows a written answer while it is written, and only from Qwen4 on Ollama (ADR-0063). Docker only.

## By design

- **Disclosure control is statistical and heuristic, not differential privacy.** MCP-PEL adds
  no noise and gives no privacy-loss bound (epsilon). What it does: a minimum group of 10 people
  before any aggregate, a release budget per grant, a tenant-wide differencing check, a cap of
  three yes/no answers per cohort, and a cumulative ledger written in the same transaction as
  each release. What these do not stop:
  - an exact average of 10 people still tells each of them something about the others;
  - several people, grants or tenants pooling what they were each allowed;
  - background knowledge the asker already has (for example, all but one salary in a group);
  - changes in the data over time (the ledger compares releases, not data versions);
  - timing, error codes and refusal patterns as signals (refusals are uniform, not proven
    silent).
  The baselines in `docs/BENCHMARKS.md` measure these controls on a fixed attack set; passing them
  is evidence, not proof.
- **Free-form model text cannot be proven leak-free.** MCP-PEL checks that numbers trace to
  released values and citations to retrieved passages, but text can still paraphrase.
  High-assurance answers use fixed forms (aggregates, yes/no).
- **Once released, data is gone.** Revocation stops future access only, and a generic MCP host
  may forward anything it receives to its own model.
- **Local means plaintext in memory on the Spark.** No confidential computing or encrypted
  compute.
- **No encryption at rest on this Spark, except backups.** Checked on 2026-12-21: the root
  filesystem (which holds PostgreSQL's data, the private artifact store, the secrets folder and
  the model weights) is plain ext4 on `nvme0n1p2`, with no LUKS or other encryption. MCP-PEL
  encrypts backups (AES-256-GCM) but not live data. Before any sensitive data, put MCP-PEL's data
  on an encrypted volume; changing the Spark's disks needs the owner (R37).
- **One gateway per Spark.** A second gateway would contest the applications.
- **Sessions live in memory.** Restarting the console or the gateway signs everyone out.
- **Other local accounts on the Spark are trusted.** Model apps listen on 127.0.0.1 without their
  own authentication (Ollama, vLLM, ComfyUI), so a process run by another account on the Spark
  could call them directly and bypass MCP-PEL. Nothing reaches them from the network: they bind
  to loopback, and Tailscale serves only `/mcp`, `/viewer`, `/workspace` and Keycloak's sign-in paths. Run MCP-PEL on a
  Spark whose local accounts you trust (R34).
- **A failed application is retried once every 10 minutes**, and an incompatible one rechecked
  once a minute (R17); between retries it answers "failed" or "incompatible".
- **Severe violations alert in the console, not on a phone.** They are recorded, quarantine their
  job and raise a critical alert in the operator console's System and Security views (R33, final
  stabilization); the console is loopback-only, so nobody is paged.

- **Two prompt-injection paths remain, bounded.** Text from the approved public feeds reaches
  `generate_text` and the digest goes to the owner's own Telegram chat under a standing approval;
  the grounding check compares numbers only, so injected wording or links can reach that chat.
  Excerpts of a document someone else shared with you reach your MCP host's model verbatim (they
  are L2 or below by rule). Neither can call a tool or widen a permission.
- **The release window does not re-check roles.** The commit re-checks the grant, user, tenant,
  client and agent, not a role removed in the up to 30 seconds between decision and commit.

## Measured limits on this Spark

- **The planner's first answer waits for its cold start.** vLLM needs about 2 to 2.5 minutes
  before the first answer; warm turns take seconds.
- **The two large models compete for memory.** Qwen4 on Ollama (about 55 GiB) and on vLLM (about
  76 GiB) cannot both be loaded; reservations make them take turns.
- **An agent's computation costs about 1.5 s.** Each one creates and deletes its own sandbox.
- **No vision on the planner.** Qwen4's vision encoder needs driver R595 or later; the planner
  runs text-only. Vision runs through Ollama.

## Dependencies to watch

- **OpenShell is pinned to 0.1.12**, because 0.1.13 has no Docker driver. Move up once upstream
  publishes it again, after re-running the device tests.
- **The Qwen3.6 fallback is device-verified with its hardened profile** (2026-12-21) and is
  wired in as the planner's reviewed fallback (`FALLBACK_APP`, used only where its weights and
  hashes are present); Qwen4 stays the planner.
- ~~`get_job_result` declares only some result shapes~~: fixed in stabilization (R20); every
  result is now also validated against its declared schema before it leaves (R06).

## D1 adapter SDK (2026-12-26, ADR-0040)

- A manifest's `max_input_label` is declared and certified; the jobs enforce L2 and below
  themselves, but the confined step does not yet see the label of what it is sent.
- Adapters are still reviewed modules in this repository: there is no plug-in loading, by design.
- Dynamic certification of a device adapter runs only on the Spark; offline only the mock runs it.

## Knowledge graph and structured output (2026-12-27, ADR-0046, ADR-0047)

- **The graph misses facts** that no single sentence states: pronouns, facts spread over sentences, unusual word
  order. How many is unmeasured until the cooling check.
- **English only** for denials, conditions, opposites and single-valued relations. In other languages a denied
  relation could be kept as a fact.
- **Contradictions are possible ones**, found from words. Different dates or contexts can explain them, and
  contradictions phrased another way are not found.
- An exported graph is the owner's own copy: deleting the document does not delete it.
- A structured output has a valid shape, not a proven content.

## Collections, retrieval, summaries and the extended planner (2026-12-31, ADR-0054 to ADR-0058)

- **None of it has run with the real model.** Access rules, citations and screens are tested with scripted answers; how good
  real summaries, comparisons and plans are is unknown.
- Search by meaning and the full hybrid have no measured quality. `auto` prefers hybrid by reasoning, not by measurement.
- The extended planner is off. Switched on, it would use instructions that no benchmark has judged; authorization does not
  depend on them.
- A summary point is checked by its words, numbers and names, not by its meaning.
- Redaction of test output works by patterns and can miss a secret. The repository's label is the control.

## Application API (2026-12-27, ADR-0045)

- On the Spark only, off by default; tested with one sample application on the same machine.
- A person's signed-in application keeps working until its five-minute token ends or the owner revokes it;
  revoking is immediate and final. There are no headless applications.
- The OpenAPI document is checked against the running API and JSON Schema, not with an OpenAPI validator.

## W6 workspace validation (2026-12-27)

- Validated with Chromium on the Spark only (desktop, tablet and phone sizes emulated). Real Mac,
  iPhone and Android browsers are R1 and need the owner's devices; WebKit or Firefox engines here
  would need a browser download.
- Chat, documents and live vision were validated with scripted model stand-ins (cooling hold).
- A device is an enrolled client; the browsers of one person on it are sessions. Per-browser
  device enrolment is not built (owner decision, W1).

## W5 mobile and live (2026-12-27, ADR-0044)

- Notifications appear only while a workspace page is open on that device; there is no web push
  (it would route through Google's or Apple's push services). Telegram (ADR-0027) is the way
  to be told when nothing is open.
- The microphone and voice sessions came later (A1, ADR-0050). Approvals are shown on a phone but decided only with
  `pelctl` or the console (owner decision).
- Tested with Chromium at phone size and a fake camera, not on a real phone (R1). The Live screen
  has been tested only with the fake vision model; the real model waits for the cooling check.

## D1 MCP server bridge (2026-12-26, ADR-0043)

- Only MCP-PEL's own server modules can run; no third-party server is bridged yet (each needs
  a reviewed runtime and the owner's approval of its download).
- A bridged result is the downstream server's text inside a closed, bounded schema: text fields
  can still carry instructions aimed at a host's model. Prefer numeric and enumerated outputs
  when reviewing a tool.
- Bridged calls are synchronous (at most the file's timeout) and have no side effects; a tool
  with effects would need its own design.

## Planner speed switches (2026-12-31, ADR-0059)

- All off. None has started on the GB10: their arguments were parsed by the pinned vLLM, no more.
- The automatic return to the validated configuration covers a server that does not start, not one that answers worse.
- Docker only. In K3s mode the gateway refuses them.

## Tools in the chat (2027-01-01, ADR-0060)

- The model's suggestion can be wrong: 23 to 25 of 26 held-back test questions got the right tool (`docs/BENCHMARKS.md`). Changes always
  wait for a click. A wrong private figure can still cost one of the person's allowed questions.
- One tool for each message. For several steps use Auto or a workflow.
- Only tools that the person's role and grant allow are offered. Approvals are decided with `pelctl` or in the console, not in the chat.
