"""Unprivileged process confinement for job executors (P3.7, ADR-0010).

This Spark's AppArmor policy forbids unprivileged user namespaces, so ``unshare`` and bubblewrap
cannot be used (checked 2026-12-20). Three kernel mechanisms need no privilege at all:

- **Landlock** (ABI 7 here): file access limited to an allowlist (read-only runtime, one
  read-write work directory), all TCP bind and connect denied, abstract UNIX sockets and signals
  to processes outside the sandbox blocked.
- **seccomp**: ``socket()`` fails, so no network and no connection to UNIX socket files such as
  the Docker socket (which Landlock alone would not stop). An adapter step (final stabilization)
  may instead open IPv4/IPv6 *stream* sockets only, and Landlock then lets it connect to its
  listed ports and nothing else (no bind, no UDP, so no DNS); ``io_uring``, ``ptrace``, ``bpf``,
  ``perf_event_open``, cross-process memory access, keyrings, mounts, namespaces and kernel
  modules fail too.
- **rlimits**: address space, CPU time, file size, open files; no core dumps.

``confine`` is one-way and applies to the calling process and everything it starts. Linux aarch64
only (the platform every manifest requires); anywhere else it refuses rather than run unconfined.
"""

from __future__ import annotations

import ctypes
import os
import platform
import resource
from collections.abc import Iterable
from pathlib import Path

_libc = ctypes.CDLL(None, use_errno=True)

# --- syscall numbers (aarch64, generic table) --------------------------------------------------
SYS_LANDLOCK_CREATE_RULESET = 444
SYS_LANDLOCK_ADD_RULE = 445
SYS_LANDLOCK_RESTRICT_SELF = 446

_DENIED_SYSCALLS_AARCH64 = {
    "socket": 198,
    "ptrace": 117,
    "bpf": 280,
    "perf_event_open": 241,
    "process_vm_readv": 270,
    "process_vm_writev": 271,
    "add_key": 217,
    "request_key": 218,
    "keyctl": 219,
    "userfaultfd": 282,
    "mount": 40,
    "umount2": 39,
    "pivot_root": 41,
    "unshare": 97,
    "setns": 268,
    "kexec_load": 104,
    "init_module": 105,
    "delete_module": 106,
    "finit_module": 273,
    "swapon": 224,
    "reboot": 142,
    "personality": 92,
    "io_uring_setup": 425,
    "io_uring_enter": 426,
    "io_uring_register": 427,
}
AUDIT_ARCH_AARCH64 = 0xC00000B7

# --- Landlock access rights -----------------------------------------------------------------
FS_EXECUTE = 1 << 0
FS_WRITE_FILE = 1 << 1
FS_READ_FILE = 1 << 2
FS_READ_DIR = 1 << 3
FS_REMOVE_DIR = 1 << 4
FS_REMOVE_FILE = 1 << 5
FS_MAKE_CHAR = 1 << 6
FS_MAKE_DIR = 1 << 7
FS_MAKE_REG = 1 << 8
FS_MAKE_SOCK = 1 << 9
FS_MAKE_FIFO = 1 << 10
FS_MAKE_BLOCK = 1 << 11
FS_MAKE_SYM = 1 << 12
FS_REFER = 1 << 13
FS_TRUNCATE = 1 << 14
FS_IOCTL_DEV = 1 << 15
FS_ALL = (1 << 16) - 1
FS_READ_ONLY = FS_READ_FILE | FS_READ_DIR
"""No FS_EXECUTE anywhere: the executor can import Python (C extensions are mapped, not
executed) but cannot run any program."""
FS_READ_WRITE = (
    FS_READ_ONLY
    | FS_WRITE_FILE
    | FS_REMOVE_DIR
    | FS_REMOVE_FILE
    | FS_MAKE_DIR
    | FS_MAKE_REG
    | FS_TRUNCATE
)
NET_BIND_TCP = 1 << 0
NET_CONNECT_TCP = 1 << 1
SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0
SCOPE_SIGNAL = 1 << 1
RULE_PATH_BENEATH = 1
RULE_NET_PORT = 2
SYS_SOCKET = 198
AF_INET, AF_INET6, SOCK_STREAM, SOCK_TYPE_MASK = 2, 10, 1, 0xF
MINIMUM_ABI = 6


class ConfinementError(RuntimeError):
    """Confinement could not be applied. The caller must not run the workload."""


class _RulesetAttr(ctypes.Structure):
    _fields_ = [
        ("handled_access_fs", ctypes.c_uint64),
        ("handled_access_net", ctypes.c_uint64),
        ("scoped", ctypes.c_uint64),
    ]


class _PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class _NetPortAttr(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("port", ctypes.c_uint64)]


class _SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_uint16),
        ("jt", ctypes.c_uint8),
        ("jf", ctypes.c_uint8),
        ("k", ctypes.c_uint32),
    ]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_uint16), ("filter", ctypes.POINTER(_SockFilter))]


def _check(result: int, what: str) -> int:
    if result < 0:
        raise ConfinementError(f"{what} failed: errno {ctypes.get_errno()}")
    return result


def landlock_abi() -> int:
    return int(_libc.syscall(SYS_LANDLOCK_CREATE_RULESET, None, 0, 1))


def _no_new_privileges() -> None:
    _check(_libc.prctl(38, 1, 0, 0, 0), "PR_SET_NO_NEW_PRIVS")


def _apply_landlock(
    read_only: Iterable[Path],
    read_write: Iterable[Path],
    connect_ports: Iterable[int] = (),
    executables: Iterable[Path] = (),
) -> None:
    abi = landlock_abi()
    if abi < MINIMUM_ABI:
        raise ConfinementError(f"Landlock ABI {abi} is below the required {MINIMUM_ABI}")
    attr = _RulesetAttr(
        handled_access_fs=FS_ALL,
        handled_access_net=NET_BIND_TCP | NET_CONNECT_TCP,
        scoped=SCOPE_ABSTRACT_UNIX_SOCKET | SCOPE_SIGNAL,
    )
    ruleset = _check(
        _libc.syscall(SYS_LANDLOCK_CREATE_RULESET, ctypes.byref(attr), ctypes.sizeof(attr), 0),
        "landlock_create_ruleset",
    )
    try:
        rules = [(p, FS_READ_ONLY) for p in read_only] + [(p, FS_READ_WRITE) for p in read_write]
        rules += [(p, FS_READ_FILE | FS_EXECUTE) for p in executables]  # single files only
        for path, access in rules:
            if not path.exists():
                continue
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                if access & FS_EXECUTE and (path.is_dir() or path.is_symlink()):
                    raise ConfinementError("an executable rule names one regular file")
                allowed = (
                    access
                    if path.is_dir()
                    else access & (FS_READ_FILE | FS_WRITE_FILE | FS_TRUNCATE | FS_EXECUTE)
                )
                beneath = _PathBeneathAttr(allowed_access=allowed, parent_fd=fd)
                _check(
                    _libc.syscall(
                        SYS_LANDLOCK_ADD_RULE, ruleset, RULE_PATH_BENEATH, ctypes.byref(beneath), 0
                    ),
                    f"landlock_add_rule({path})",
                )
            finally:
                os.close(fd)
        for port in connect_ports:
            if not 0 < port < 65536:
                raise ConfinementError("bad port")
            net = _NetPortAttr(allowed_access=NET_CONNECT_TCP, port=port)
            _check(
                _libc.syscall(SYS_LANDLOCK_ADD_RULE, ruleset, RULE_NET_PORT, ctypes.byref(net), 0),
                f"landlock_add_rule(port {port})",
            )
        _check(_libc.syscall(SYS_LANDLOCK_RESTRICT_SELF, ruleset, 0), "landlock_restrict_self")
    finally:
        os.close(ruleset)


def _apply_seccomp(tcp: bool = False) -> None:
    """``tcp``: allow ``socket(AF_INET|AF_INET6, SOCK_STREAM, ...)`` and nothing else of
    ``socket()``; Landlock decides which ports such a socket may connect to."""
    denied = sorted(set(_DENIED_SYSCALLS_AARCH64.values()) - ({SYS_SOCKET} if tcp else set()))
    count = len(denied)
    program = [
        _SockFilter(0x20, 0, 0, 4),  # ld arch
        _SockFilter(0x15, 1, 0, AUDIT_ARCH_AARCH64),  # jeq arch -> skip kill
        _SockFilter(0x06, 0, 0, 0x80000000),  # ret KILL_PROCESS
        _SockFilter(0x20, 0, 0, 0),  # ld nr
    ]
    if tcp:
        # if nr == socket: (domain is AF_INET or AF_INET6) and (type & mask) == SOCK_STREAM,
        # else EPERM. seccomp_data: nr@0, arch@4, ip@8, args[0]@16, args[1]@24 (low words).
        program += [
            _SockFilter(0x15, 0, 8, SYS_SOCKET),  # jeq socket ? next : skip the 8 below
            _SockFilter(0x20, 0, 0, 16),  # ld args[0] (domain)
            _SockFilter(0x15, 1, 0, AF_INET),  # jeq AF_INET -> type check
            _SockFilter(0x15, 0, 4, AF_INET6),  # jeq AF_INET6 ? type check : deny
            _SockFilter(0x20, 0, 0, 24),  # ld args[1] (type)
            _SockFilter(0x54, 0, 0, SOCK_TYPE_MASK),  # and mask
            _SockFilter(0x15, 0, 1, SOCK_STREAM),  # jeq stream ? allow : deny
            _SockFilter(0x06, 0, 0, 0x7FFF0000),  # ret ALLOW
            _SockFilter(0x06, 0, 0, 0x00050000 | 1),  # ret ERRNO(EPERM)
            _SockFilter(0x20, 0, 0, 0),  # ld nr again for the deny list
        ]
    for index, number in enumerate(denied):
        program.append(_SockFilter(0x15, count - index, 0, number))  # jeq nr -> ret errno
    program.append(_SockFilter(0x06, 0, 0, 0x7FFF0000))  # ret ALLOW
    program.append(_SockFilter(0x06, 0, 0, 0x00050000 | 1))  # ret ERRNO(EPERM)
    array = (_SockFilter * len(program))(*program)
    fprog = _SockFprog(len(program), array)
    _check(_libc.prctl(22, 2, ctypes.byref(fprog), 0, 0), "PR_SET_SECCOMP")


def user_tasks(uid: int | None = None) -> int:
    """Tasks (threads) this user has now, from /proc: RLIMIT_NPROC counts all of them."""
    uid = os.getuid() if uid is None else uid
    total = 0
    for status in Path("/proc").glob("[0-9]*/status"):
        try:
            fields = dict(
                line.split(":", 1) for line in status.read_text().splitlines() if ":" in line
            )
        except OSError:
            continue  # the process ended meanwhile
        if int(fields.get("Uid", "-1").split()[0]) == uid:
            total += int(fields.get("Threads", "1").strip())
    return total


def _apply_rlimits(memory_mib: int, cpu_seconds: int, max_tasks: int | None = None) -> None:
    limits = {
        resource.RLIMIT_AS: memory_mib * 1024 * 1024,
        resource.RLIMIT_CPU: cpu_seconds,
        resource.RLIMIT_FSIZE: 64 * 1024 * 1024,
        resource.RLIMIT_NOFILE: 64,
        resource.RLIMIT_CORE: 0,
    }
    if max_tasks is not None:
        # Without a systemd scope (no TasksMax), cap new processes and threads here (R52).
        # RLIMIT_NPROC counts every task of this user, so the cap is what exists plus the margin.
        # This task already counts, as it does under a scope's TasksMax.
        limits[resource.RLIMIT_NPROC] = user_tasks() + max_tasks - 1
    for name, value in limits.items():
        resource.setrlimit(name, (value, value))


def confine(
    *,
    read_only: Iterable[Path],
    read_write: Iterable[Path],
    memory_mib: int,
    cpu_seconds: int,
    max_tasks: int | None = None,
    connect_ports: Iterable[int] = (),
    executables: Iterable[Path] = (),
) -> None:
    """Confine the current process for good. Raises ConfinementError if any layer fails.
    ``max_tasks``: a process and thread cap when no systemd scope provides one.
    ``connect_ports``: TCP ports the process may connect to (an adapter step's one model port);
    empty means no network at all.
    ``executables``: single program files (and their loader) the process may run; empty, as for
    every step but the PDF reader, means no program at all."""
    if platform.system() != "Linux" or platform.machine() != "aarch64":
        raise ConfinementError("confinement is implemented for Linux aarch64 only")
    _no_new_privileges()
    _apply_rlimits(memory_mib, cpu_seconds, max_tasks)
    ports = sorted(set(connect_ports))
    _apply_landlock(list(read_only), list(read_write), ports, list(executables))
    _apply_seccomp(tcp=bool(ports))
