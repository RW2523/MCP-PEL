# ADR-0010: Worker isolation baseline

Status: Accepted (P3.7, 2026-12-20). Applies to every job capability; real applications (P4 on)
add their own container profile on top.

## Context

A job executor runs code on behalf of a user: today a mock task, later model calls, document
processing and agent steps. Even with a verified execution grant (P3.3), the code itself must not
be able to reach the network, the database, the project's secrets, the Docker socket, other
users' files, or start programs.

What this Spark allows (checked 2026-12-20, read-only):

- `kernel.apparmor_restrict_unprivileged_userns=1`: unprivileged user namespaces are blocked, so
  `unshare` fails, and bubblewrap fails too (`setting up uid map: Permission denied`; with only
  network namespaces, `loopback: Failed RTM_NEWADDR`). Changing that sysctl or AppArmor policy is
  a system change and is not proposed.
- Landlock is enabled, ABI 7.
- seccomp and rlimits are available to any process.

## Decision

Each job attempt runs in a separate process, `python -I -m pel_core.sandbox.executor`, started by
`SandboxRunner` with an empty environment (only `PATH` and `LANG`), a new session, its own
owner-only work directory and closed file descriptors. Before reading any input, the executor
confines itself (`pel_core.sandbox.confine`):

| Layer | Effect |
|---|---|
| `PR_SET_NO_NEW_PRIVS` | no privilege gain, ever; required for the next two |
| rlimits | address space (default 1 GiB), CPU seconds, 64 MiB files, 64 open files, no core dumps |
| Landlock filesystem | read-only: the Python runtime, the project code, `/usr`, `/lib`, `ld.so.cache`, `/dev/urandom`; read-write: the work directory and `/dev/null`; **no execute right anywhere**, so no program can be started |
| Landlock network | all TCP bind and connect denied |
| Landlock scoping | abstract UNIX sockets and signals to processes outside the sandbox denied |
| seccomp | `socket()` fails (so no UDP, no raw sockets, and no connection to UNIX socket files such as the Docker socket, which Landlock alone does not cover); `io_uring`, `ptrace`, `bpf`, `perf_event_open`, `process_vm_*`, keyrings, `userfaultfd`, mounts, `unshare`/`setns`, kernel modules, `kexec`, `swapon`, `reboot`, `personality` fail; any other architecture is killed |

The executor verifies the execution grant itself, with the public key it is given, runs only the
capability named in the grant, and returns one bounded JSON object of scalars. The runner kills
the whole process group on timeout or cancellation and removes the work directory. The
executor's output carries no authority.

The real-mode gateway's worker always uses the sandbox. In-process handlers remain only for
tests of the job store.

## Not covered (known limits)

- **Fork bombs and thread counts** are not capped: `RLIMIT_NPROC` counts every process of the
  user. A cgroup limit (systemd user scope or a container) is the fix; planned with the first real
  adapter's container profile (P4) or P9.
- **CPU and memory are per-process limits**, not cgroup limits; a confined process cannot exceed
  them, but there is no shared cap across several executors beyond the reservation ledger (P3.6).
- **Reading the runtime directories** (`/usr`, the Python installation, the project code) is
  allowed. They hold no secrets; the project's secrets live in `~/.config/mcp-pel`, which is not.
- **Linux aarch64 only.** Anywhere else, confinement refuses and the job does not run.
- Kernel vulnerabilities are out of scope (THREAT_MODEL.md).

## Amendment (audit, 2026-12-21)

The runner drains the child's output while it runs (output over the 64 KiB pipe buffer used to
block the child until the timeout). Still open: no process-count cap or cgroup (deferred to P6).

## Consequences

Every new job capability needs a handler registered in the executor and must work with no network
and no program execution. Applications that need a network service (vLLM, ComfyUI) run as their
own reviewed containers on loopback; executors will reach them only through a narrow, explicitly
allowlisted channel added with that adapter, never through general networking.
