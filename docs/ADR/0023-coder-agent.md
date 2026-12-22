# ADR-0023: The coder agent profile (E3)

Status: Accepted (2026-12-22, owner decision "Build it locked down"; ADR-0022's open question).

## Context

The extended requirements (section 7) ask for a coding agent: code generation and change,
repository understanding, review and bug finding, unit-test generation and execution, in an
isolated workspace, with reviewable diffs, human approval before anything lands in an existing
repository, and local Git commits. The owner approved it on 2026-12-22 with these limits:
- no unrestricted host shell, no credential access, no automatic remote push, no dependency
  installation;
- full authorization, cancellation, audit and disclosure controls;
- no separate execution architecture: reuse the agent framework (ADR-0017), the worker pools
  (ADR-0021), the sandboxes (ADR-0022), approvals (ADR-0016) and write permits (ADR-0019).

## Decision

1. **A reviewed profile, `coder_v1`, run by `run_agent`.** It is the same job, worker pool
   (`agent`), planner (Qwen4 through a lifecycle lease), turn, time and denial budgets, and
   per-action authorization as every agent. Its tools are the workspace tools only:
   - `list_files`, `read_file`, `search_code`;
   - `write_file`, `replace_in_file`, `delete_file`;
   - `run_tests`.

   A profile may list data tools or workspace tools, never both, so private data never meets code
   that could carry it into a diff. Coder profiles may use up to 24 turns, 1,800 s and 120 s per
   test run; others keep their limits.
2. **Repositories are registered by the owner, never named by a caller.**
   - **Registry file:** `~/.config/mcp-pel/coding_repositories.toml` (`PEL_CODE_REPOSITORIES`),
     owner-written, outside Git because it holds machine paths.
   - **Each entry:** a resolved local working copy, the branch to copy, the tenant and the people
     who may use it, a label (L0–L3), extra exclusions, a test folder and size limits.
   - **Refused at load:** paths under `~/.ssh`, `~/.gnupg`, `~/.aws`, `~/.kube` and MCP-PEL's own
     configuration and data, a symlinked or group-writable registry, and unknown fields. A
     malformed registry stops the gateway. With no registry, the coder is not offered.
3. **Two independent checks decide access.**
   - **The policy:** `private_code_v1` permits the `developer` role to read code repositories
     (resource `code_repository`, operations `read_code`, `apply_change`).
   - **The registry entry:** lists the tenant and the people; delegated agents are never admitted.

   The owner adds or removes the role with `pelctl add-role` and `pelctl remove-role`. Both
   checks run at submission, at the start of the job, before every workspace action (so
   revocation stops a session mid-run) and again in the apply job.
4. **The workspace is MCP-PEL's own copy, held as data.**
   - **The copy:** taken from the committed tree of the registered branch with Git plumbing
     (`ls-tree`, `cat-file`). No hook, filter driver, attribute driver or file-system monitor
     runs, and the person's uncommitted work is never read.
   - **Left out:** secrets by pattern (`.env*`, keys, certificates, credential files), the entry's
     exclusions, links, submodules, binaries, files over 256 KiB, and anything past the size
     limits. Left-out paths cannot be written either.
   - **Edits:** every edit is a data operation MCP-PEL checks: plain relative paths, never
     `.git`, text only, bounded sizes. Search is literal, never a model-supplied regular
     expression.
5. **Only tests execute, and only in the agent sandbox.**
   - **What runs:** `run_tests` sends the current files to the configured backend (OpenShell by
     default, or the confined backend), unpacked as plain files into a scratch folder.
   - **The runner:** MCP-PEL's fixed `unittest` runner, in-process. The model chooses only a file
     pattern.
   - **Limits:** no network, no credentials, no host files, the profile's memory and time caps.
     The tests' own writes are discarded with the sandbox.
   - **No installs:** neither image installs packages, so tests use the standard library;
     `pytest`-style tests are not discovered.
6. **A change is a proposal.**
   - **Recording:** at the end of the job, MCP-PEL computes a Git-compatible diff against the
     base commit and stores it as a private artifact, with the repository's label and a 7-day
     lifetime. It records a row in `pel.code_changes` (migration 0016).
   - **Release:** the caller gets the change id, base commit, diff SHA-256, artifact id and
     counts. The paths, the diff and the answer are added only when the label is releasable (L2
     or lower).
   - **Review:** the owner reviews the exact diff with `pelctl show-change`. It checks the bytes
     against the recorded digest.
7. **Applying is a separate, approved write.**
   - **The approval:** `apply_code_change` requests an approval bound to the change id,
     repository, base commit, diff SHA-256 and person (`change_digest`). The owner decides with
     `pelctl approve` or `pelctl deny`.
   - **The job:** a `private_write` job in the CPU pool, never attempted twice. It binds the
     approval to itself, then re-checks:
     - the owner;
     - the registry entry and the policy;
     - the approval;
     - the diff bytes against their digest;
     - every path against today's exclusions.
   - **The commit:** one commit on the recorded base, built in a temporary index, on the new
     branch `pel-coder/<change id>`. `update-ref` refuses if that branch exists.
   - **What never changes:** the working tree, the checked-out branch and every other ref.
   - **Git settings:** `/usr/bin/git` with fixed arguments, empty global and system
     configuration, `core.hooksPath=/dev/null`, `core.fsmonitor=false`,
     `protocol.allow=never`, and no signing.
   - **No remote commands:** no remote command exists in the module, and a test pins this.
8. **Side-effect class.** The commit lands in a repository on the Spark, on a new branch, with no
   network. It is a `private_write` behind the write permit (`private_writes_v1` now lists
   `apply_code_change` for `developer`), plus the digest-bound approval. External effects stay
   refused until the E5b egress ADR.

## Consequences

- **Verification.** Unit tests run real Git against repositories carrying traps (hooks, filter
  drivers, an fs-monitor, a remote, secrets, links, binaries, uncommitted edits); none fires or
  leaks. Service tests cover the whole flow over HTTP with real tokens, the confined sandbox
  running the tests, approval, commit and tampering. A device test runs the real Qwen4 planner
  with OpenShell (`tests/services/test_e3_coder_device.py`).
- **Context.** The coder sees at most about 24,000 characters of recent results; older results
  are folded to their outcome and can be read again. A chat message is capped at 32,000
  characters.
- **Limitations:**
  - Python `unittest` only: no `pytest` and no other languages' test runners, because nothing is
    installed in the sandbox images. A reviewed image with more tools would be an owner decision.
  - The diff is shown as text, so binary files are never edited.
  - The registry has no expiry of its own; the role and the registry entry are the time limits.

## Alternatives considered

- **A persistent OpenShell sandbox per session, edited with shell commands.** Rejected: it gives
  the model a shell and makes every edit an execution. Holding the files as data keeps edits
  checkable and leaves execution to the one place that is confined.
- **Applying with `git apply` in the working tree, or `git commit` on the current branch.**
  Rejected: it would touch the person's uncommitted work and run their hooks.
- **Letting the agent call `apply_code_change`.** Rejected: an approval needs a person. The tool
  is not an agent tool, and the apply handler is kept out of the agent's reachable handlers.
