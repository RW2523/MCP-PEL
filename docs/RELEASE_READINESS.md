# Open-source release readiness

**Open work moved to [FINAL_ACCEPTANCE_CHECKLIST.md](FINAL_ACCEPTANCE_CHECKLIST.md) (2026-12-31); candidate: [0.4.0rc1](RELEASE_NOTES_0.4.0rc1.md).**
First assessed 2026-12-27 on branch `stage2-f1`. The repository `RW2523/MCP-PEL` has been public since 2026-12-21, so the
code is already readable. This page asks a different question: **is it ready to be announced as a release that
other people should run?**

## Answer: not yet

It could be shared as a **developer preview for synthetic data** once the first four items below are done. It should not
be offered as ready for private data until the last two are.

| # | Must be done first | Who | For |
|---|---|---|---|
| 1 | Done 2026-12-27 (owner's OK): this branch is merged, and `main` passes its checks on both of GitHub's machines, ARM64 included (`29e470a`) | none | preview |
| 2 | Switch on GitHub's private vulnerability reporting (repository settings, Security). It is off | owner | preview |
| 3 | Done again 2026-12-31 (owner's OK): all 166 locked packages scanned, the newer npm ones included; no known advisory ([VULNERABILITY_SCAN.md](VULNERABILITY_SCAN.md)). Repeat it when a lock changes | none | preview |
| 4 | Done: Mac check passed and `v0.3.0` tagged on `85fdb02` (2026-12-30) | owner | preview |
| 5 | Refresh the container images with fixable critical findings (R58), then repeat the hardware tests | owner's OK, GPU | real use |
| 6 | Independent security review, and encryption at rest | owner | real use |

## Checked

| Area | State | Evidence |
|---|---|---|
| Licence | ready | Apache-2.0 `LICENSE` in the repository |
| Dependency licences | ready, with notes | [LICENSES.md](LICENSES.md): psycopg is LGPL (used unmodified); Grafana is AGPL (optional, own container); cedarpy is Apache-2.0 by the licence file it installs |
| Model licences | **needs care** | Models are downloaded by the operator, not shipped. DreamShaper 8's licence is inferred, not stated by its author: confirm it or name another default |
| Third-party code | ready | none copied in; container images are pinned by digest and not redistributed |
| Secrets | ready | `make secrets-scan` clean; every unpushed commit was checked for keys and tokens before pushing; GitHub's secret scanning and push protection are on |
| Real data | ready | synthetic people and records only |
| Personal details | **owner's choice** | Public by earlier approval: the author's e-mail in the history, and in a few documents the Spark's Tailscale name and a Mac's name. They give no access, but a release could drop the names |
| Builds from a clean copy | ready for the offline part | a fresh clone with an empty home folder: installed from the lock file, 1,885 tests passed, 2 skipped, documents current |
| Runs from a clean copy | **not checked** | the services, sign-in and models were set up once, on this Spark, and not again from nothing |
| Other machines | **not checked** | one DGX Spark. The offline tests pass on GitHub's ARM64 and x86 machines, but on x86 the confined steps refuse to run, so no model, document or image job works there |
| Documentation | ready for a preview | install, configuration, guides for users, connections, developers and the API, tool reference, limitations, threat model |
| Generated documents | ready | `make docs` fails when the tool, API, capability or licence documents are out of date |
| Contribution and security pages | partly | `CONTRIBUTING.md` is current; `SECURITY.md` has no private channel until item 2 |
| Code of conduct, issue templates, support promise | missing | decide whether contributions are wanted |
| Versions | partly | `v0.1.0`, `v0.2.0` and `v0.3.0` exist; the package version is `0.4.0rc1`, not tagged; the changelog is current. No GitHub release and no signed artifacts |
| Vulnerabilities | **open findings** | [IMAGE_SCAN.md](IMAGE_SCAN.md) (2026-12-31): 382 critical in third-party images, 299 of them fixable (218 on 2026-12-23; most of the rise is the TensorRT-LLM image, scanned for the first time). The new ones are not examined one by one |

## Claims a release may make today

- "A standard MCP server that runs local models on a DGX Spark and releases only what a policy allows."
- "Tested with synthetic data on one DGX Spark"; per tool, the evidence in the capability inventory.

It must **not** claim: ready for private data, independently reviewed, guaranteed free of leaks, supported on other
hardware, tested on phones, or that computer automation or full-duplex voice exist.

## Suggested order

Item 2; then, with the owner's OK, a `v0.4.0-rc.1` pre-release with [its notes](RELEASE_NOTES_0.4.0rc1.md); then items 5 and 6 before anyone uses real data. Nothing here is
published, merged or tagged without the owner's approval.
