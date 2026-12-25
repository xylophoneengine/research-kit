"""rk run [-C <task worktree>] [--who <name>] -- <command> [args]: one command under
an operating-system sandbox that lets it write only inside the current task worktree (a
linked git worktree) and the temp folders (DB-254, D-541, D-542). --who has no
effect: rk takes it out first (DB-287). Inside, any script may run; file reads stay
as they are. With -C <dir> (absolute, or relative to the current folder) the worktree
is found from <dir> instead, with the same checks, and the command runs in <dir>
(DB-277: where a shell's cd does not last to the next call, as for a Claude Code
teammate). Without -C in a folder that is no task worktree, the command runs there
writing only to the temp folders, and once it has started one stderr line says so
(D-573: any line, reads included, for an agent without a task worktree).

No route to a program outside the sandbox (D-548, D-552: as sandbox-runtime, the
sandbox behind Claude Code, does without its proxy): such a program would write for
the command, and so would one reached over the network (ssh to a VM or to localhost,
a daemon on a localhost port). No network: on macOS every connect, send and bind is
denied, localhost included, except name lookups (mDNSResponder) and Unix sockets in
the run's own temp folder; on Linux Landlock denies every TCP connect and bind, and a
seccomp filter lets socket(2) make route netlink sockets only (no IP, UDP, Unix or
vsock socket, so no DNS either) and denies io_uring. On macOS Mach services work only
from sandbox-runtime's list, and Apple Events, Launch Services opens and launchd jobs
are denied; launchctl and pmset do not start (MAC_NO_START). So installs and downloads
(pip, npm, uv sync), ssh, a local test server and daemon tools (podman, docker, tmux,
D-Bus, systemd-run, ssh-agent) fail inside rk run with the command's own error
(Operation not permitted): such a line goes to the lead. Python's multiprocessing
Manager fails too (its Unix socket), and on Linux with Python 3.14+ so does the default
process pool (forkserver; the fork start method works).

macOS: /usr/bin/sandbox-exec with a profile that allows by default (survey M1: any
script runs) and denies every write except there. Linux: Landlock ABI 4 or newer
(kernel 6.7+: below it TCP cannot be denied) plus the seccomp filter, both applied in
the forked child before exec. Elsewhere, with -C outside a linked worktree on a task
branch t/<T-id> (D-563), or where the sandbox cannot be applied (no Landlock, an
older ABI, already inside a sandbox that forbids another one: survey X1), rk run
refuses with one line and exit 126: the line goes to the lead as before (fail
closed).

Switched off (D-692): with "sandbox": "off" in the main checkout's pm/config.json rk
run starts nothing (one line, exit 126) and the guard no longer refuses a teammate's
line for being more than a read or a test. The command is then run by itself, so the
agent tool sees it and its own prompts, rules or sandbox decide. rk run never passes it
on unsandboxed: a permission rule that lets rk through would let any command through.

Paths come from the files and the system only, never from the caller's environment
(GIT_DIR, TMPDIR and HOME could name any folder). Caches that tools write under the
home folder go to a temp folder of this run (survey X2), removed after it; in a
temp-only run ruff's and mypy's caches too. uv starts with an empty cache there: `uv
run` works in a project that is synced already; one that must install fails (no
network).
Ceilings: the temp folders are shared with every other session (the lead's and the
teammates' scratch folders: read a script there before running it); on Linux signals
are not limited (pkill can stop the user's other processes; Landlock ABI 6 could);
metadata calls Landlock cannot restrict (chmod, chown, utime, xattr of the user's
files elsewhere); hard links into the worktree made before the run; a background
process the command leaves behind stays sandboxed but outlives the .git pointer
check."""

from __future__ import annotations

import ctypes
import functools
import os
import platform
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

REFUSED: int = 126
USAGE: str = (
    "usage: rk run [-C <task worktree>] [--who <name>] -- <command> [args]"
)
TEMP_ONLY: str = (  # D-573: the stderr notice of a run with no task worktree
    "rk run: the current folder is no task worktree: this run writes only to the "
    "temp folders (rk run -C <your task worktree> -- ... writes there too)."
)
SWITCHED_OFF: str = (  # D-692
    'rk run: switched off ("sandbox": "off" in pm/config.json), nothing was run; run '
    "the command by itself: your agent tool's own permission check decides."
)
SANDBOX_EXEC: str = "/usr/bin/sandbox-exec"
CS_DARWIN_USER_TEMP_DIR: int = 65537  # confstr name: the user's temp folder
# survey X2: caches a tool would write under the home folder (the variable, the
# folder inside this run's temp folder)
CACHE_VARS: tuple[tuple[str, str], ...] = (
    ("XDG_CACHE_HOME", "cache"), ("MPLCONFIGDIR", "matplotlib"),
    ("PYTHONPYCACHEPREFIX", "pycache"), ("PIP_CACHE_DIR", "pip"),
    ("UV_CACHE_DIR", "uv"),  # DB-283: beats XDG_CACHE_HOME and uv.toml's cache-dir
)
# DB-286: caches next to the code, which only a run in a task worktree can write (there
# they stay, warm); ruff stops without its cache
TEMP_ONLY_VARS: tuple[tuple[str, str], ...] = (
    ("RUFF_CACHE_DIR", "ruff"), ("MYPY_CACHE_DIR", "mypy"),
)
# devices a command may write: terminals and already open fds only (crit1 M4)
DEV_MAC: str = (
    '(literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") '
    '(subpath "/dev/fd")'
)
DEV_LINUX: tuple[str, ...] = ("/dev/null", "/dev/zero", "/dev/tty", "/dev/pts")
# sandbox-runtime's Mach allow list (Apache-2.0; src/sandbox/macos-sandbox-utils.ts at
# 18a8172: the base list, then the two names its allow-by-default mode adds)
MACH_ALLOW: tuple[str, ...] = (
    "com.apple.audio.systemsoundserver", "com.apple.distributed_notifications@Uv3",
    "com.apple.FontObjectsServer", "com.apple.fonts", "com.apple.logd",
    "com.apple.lsd.mapdb", "com.apple.PowerManagement.control",
    "com.apple.system.logger", "com.apple.system.notification_center",
    "com.apple.system.opendirectoryd.libinfo",
    "com.apple.system.opendirectoryd.membership", "com.apple.bsd.dirhelper",
    "com.apple.securityd.xpc", "com.apple.coreservices.launchservicesd",
    "com.apple.FSEvents", "com.apple.sysmond",
)
# programs that change the user's Mac through a service no rule above closes: `launchctl
# disable` switched off a background service for the next login (DB-340)
MAC_NO_START: tuple[str, ...] = ("/bin/launchctl", "/usr/bin/pmset")
MDNS: str = "/private/var/run/mDNSResponder"  # name lookups: the one way out (D-552)
# macOS profile: the deny line is sandbox-runtime's allow-by-default one; a signal
# reaches only what runs in the same sandbox (E-4: a pkill in a test ended the user's
# programs); file-revoke would cut off a terminal and end what reads there. Later rules
# win, so the allows follow their deny and the .git pointer's deny comes last
PROFILE: str = """(version 1)
(allow default)
(deny appleevent-send file-mount file-revoke job-creation lsopen mach-lookup
  mach-priv-task-port mach-task-name network* process-info-setcontrol signal
  system-socket)
(deny file-ioctl (regex #"^/dev/bpf"))
(deny process-exec* {no_start})
(allow mach-priv-task-port signal (target same-sandbox))
(allow mach-lookup {mach})
(allow system-socket (require-all (socket-domain AF_SYSTEM) (socket-protocol 2)))
(allow system-socket (socket-domain AF_UNIX))
(allow network-outbound (remote unix-socket (subpath (param "RUN"))))
(allow network-bind (local unix-socket (subpath (param "RUN"))))
(allow network-outbound (remote unix-socket (path-literal "{mdns}")))
(deny file-write*)
(allow file-write* {wt}{temps} {devs})
{git}"""
# Landlock (include/uapi/linux/landlock.h); the calls are 444..446 on x86_64 and arm64
LL_CALLS: dict[str, tuple[int, int, int]] = {
    "x86_64": (444, 445, 446), "aarch64": (444, 445, 446), "arm64": (444, 445, 446),
}
LL_MIN: int = 4  # ABI 4 (Linux 6.7): TCP rights (D-552); 3 denies truncate (crit1 B2)
LL_VERSION: int = 1  # LANDLOCK_CREATE_RULESET_VERSION
# LANDLOCK_ACCESS_NET_BIND_TCP | CONNECT_TCP, with no port allowed: no TCP at all, as
# in sandbox-runtime's empty network namespace (a bound port would serve no one here)
NET_TCP: int = (1 << 0) | (1 << 1)
LL_PATH_BENEATH: int = 1  # LANDLOCK_RULE_PATH_BENEATH
PR_SET_NO_NEW_PRIVS: int = 38
FS_WRITE_FILE: int = 1 << 1
FS_TRUNCATE: int = 1 << 14  # ABI 3
FS_REFER: int = 1 << 13  # ABI 2
# remove dir, remove file, make char, dir, reg, sock, fifo, block, sym (ABI 1)
FS_TREE: int = sum(1 << b for b in (4, 5, 6, 7, 8, 9, 10, 11, 12))
# seccomp-bpf (linux/seccomp.h, linux/filter.h, linux/audit.h), sandbox-runtime's rule
# (vendor/seccomp-src/seccomp-unix-block.c) widened to its empty network namespace
# (D-552): every socket(2) but a NETLINK_ROUTE one (IP, UDP, Unix, vsock, packet,
# other netlink, ...) and io_uring_setup / enter / register fail with EPERM, on every
# Landlock ABI (its net rights know TCP only); socketpair stays (its pair reaches no
# other program), route netlink too (interface lookups: getifaddrs, AI_ADDRCONFIG;
# crit1 R3-3: NETLINK_USERSOCK would reach user-space listeners). A call of another
# ABI (32-bit, x32) kills the process.
SECCOMP_ARCH: dict[str, tuple[int, int]] = {  # machine: (AUDIT_ARCH_*, socket nr)
    "x86_64": (0xC000003E, 41), "aarch64": (0xC00000B7, 198),
    "arm64": (0xC00000B7, 198),
}
IO_URING: tuple[int, int, int] = (425, 426, 427)  # the same on every arch since 5.1
AF_NETLINK: int = 16
NETLINK_ROUTE: int = 0
PR_SET_SECCOMP: int = 22
SECCOMP_MODE_FILTER: int = 2
RET_ALLOW: int = 0x7FFF0000
RET_EPERM: int = 0x00050000 | 1  # SECCOMP_RET_ERRNO | EPERM
RET_KILL: int = 0x80000000  # SECCOMP_RET_KILL_PROCESS


class Refused(Exception):
    """rk run cannot sandbox this run; the message says why."""


# ---- where a run may write ----------------------------------------------------------


def task_worktree(cwd: str, what: str = "the current folder") -> Path:
    """The top folder of the linked git worktree that holds `cwd` (`what` in the
    refusal), read from its `.git` pointer file and the back link in the main repo's
    git folder; its HEAD must be a task branch t/<T-id> (D-563: not the lead's dev
    worktree, not a detached HEAD)."""
    here: Path = Path(os.path.realpath(cwd))
    dot: Path | None = next(  # the nearest one decides, whatever it is
        (d / ".git" for d in (here, *here.parents) if os.path.lexists(d / ".git")), None
    )
    gd: Path | None = None if dot is None else _worktree_git(dot)
    if dot is None or gd is None:
        raise Refused(f"{what} is not inside a linked git worktree (name the task "
                      "worktree: rk run -C <task worktree> -- <command>)")
    top: Path = dot.parent
    common: Path = Path(os.path.realpath(gd.parent.parent))
    if top == common or top in common.parents:
        raise Refused("the worktree holds the main repository")
    if str(top) in ("/", _home()):
        raise Refused("the worktree is the home or root folder")
    try:
        head: str = (gd / "HEAD").read_text(encoding="utf-8", errors="replace")
    except OSError:
        head = ""
    if not head.startswith("ref: refs/heads/t/"):
        raise Refused("the worktree is not on a task branch t/<T-id>")
    return top


def _worktree_git(dot: Path) -> Path | None:
    """The folder that git keeps for the linked worktree whose pointer file is `dot`;
    None when `dot` is no such file or that folder does not link back to it."""
    if dot.is_symlink() or not dot.is_file():
        return None
    text: str = dot.read_text(encoding="utf-8", errors="replace").strip()
    if not text.startswith("gitdir:"):
        return None
    gd: Path = Path(os.path.realpath(dot.parent / text[len("gitdir:"):].strip()))
    back: Path = gd / "gitdir"
    if gd.parent.name != "worktrees" or not back.is_file():
        return None
    link: str = back.read_text(encoding="utf-8", errors="replace").strip()
    return gd if os.path.realpath(gd / link) == str(dot) else None


def _home() -> str:
    """The user's home folder, as the system knows it (not HOME)."""
    import pwd  # POSIX only; rk run refuses elsewhere first
    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def temp_roots() -> list[Path]:
    """The system's temp folders, real paths, from the system (not TMPDIR, TEMP or TMP:
    the caller sets those); Refused when it names none that is there."""
    names: list[str] = ["/tmp", "/var/tmp"]
    if sys.platform == "darwin":
        try:
            names.insert(0, os.confstr(CS_DARWIN_USER_TEMP_DIR) or "/tmp")
        except OSError as e:  # DB-318: inside Codex's read-only sandbox
            raise Refused(f"macOS does not name the temp folder here ({e.strerror}; "
                          "already inside a sandbox?)") from e
    elif sys.platform == "win32":  # a \tmp on the drive is any folder there
        from research_kit.scripts import windows  # only here: this file runs alone too

        names = windows.temp_folders()
    else:
        names.append("/dev/shm")
    out: list[Path] = []
    for n in names:
        p: Path = Path(os.path.realpath(n))
        if p.is_dir() and p not in out:
            out.append(p)
    if not out:  # a folder from anywhere else would be the caller's choice
        raise Refused("the system names no temp folder that is there")
    return out


# ---- macOS --------------------------------------------------------------------------


def mac_argv(top: Path | None, temps: list[Path], run_dir: Path,
             cmd: list[str]) -> list[str]:
    """sandbox-exec's argv for `cmd`: writes only under `top` (None: no worktree,
    D-573) and `temps`, never to the worktree's .git pointer; Unix sockets only
    under `run_dir`."""
    params: list[str] = ["-D", f"RUN={run_dir}"]
    if top is not None:
        params += ["-D", f"WT={top}", "-D", f"GIT={top / '.git'}"]
    rules: list[str] = []
    for i, t in enumerate(temps):
        params += ["-D", f"T{i}={t}"]
        rules.append(f'(subpath (param "T{i}"))')
    profile: str = PROFILE.format(
        mach=" ".join(f'(global-name "{n}")' for n in MACH_ALLOW), mdns=MDNS,
        temps=" ".join(rules), devs=DEV_MAC,
        no_start=" ".join(f'(literal "{p}")' for p in MAC_NO_START),
        wt="" if top is None else '(subpath (param "WT")) ',
        git="" if top is None else '(deny file-write* (literal (param "GIT")))\n',
    )
    return [SANDBOX_EXEC, "-p", profile, *params, "--", *cmd]


def _mac_sandbox(cmd: list[str], top: Path | None, temps: list[Path],
                 scratch: Path) -> list[str]:
    """The argv that starts `cmd` under sandbox-exec; Refused when a harmless command
    does not start that way."""
    if not os.path.isfile(SANDBOX_EXEC):
        raise Refused(f"{SANDBOX_EXEC} is missing")
    probe: subprocess.CompletedProcess[bytes] = subprocess.run(
        mac_argv(top, temps, scratch, ["/usr/bin/true"]), capture_output=True
    )
    if probe.returncode != 0:  # X1: sandbox_apply fails inside another sandbox
        raise Refused("the macOS sandbox cannot be applied here (already inside "
                      "a sandbox?)")
    return mac_argv(top, temps, scratch, cmd)


# ---- Linux: Landlock and seccomp ----------------------------------------------------


class _RulesetAttr(ctypes.Structure):
    """struct landlock_ruleset_attr: the rights that need a rule."""

    _fields_ = [("handled_access_fs", ctypes.c_uint64),
                ("handled_access_net", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    """struct landlock_path_beneath_attr: the rights below one folder."""

    _pack_ = 1
    _layout_ = "ms"  # what _pack_ alone means; Python 3.15 warns without it
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class _SockFilter(ctypes.Structure):
    """struct sock_filter: one row of a BPF program."""

    _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8),
                ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]


class _SockFprog(ctypes.Structure):
    """struct sock_fprog: a BPF program, its length and its rows."""

    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def _libc() -> ctypes.CDLL:
    """The C library of this process; a failed call leaves its errno."""
    return ctypes.CDLL(None, use_errno=True)


def _check(rc: int, what: str) -> int:
    """`rc` of a libc call; OSError with errno when it failed."""
    if rc < 0:
        err: int = ctypes.get_errno()
        raise OSError(err, f"{what}: {os.strerror(err)}")
    return rc


def landlock_abi() -> int:
    """The kernel's Landlock ABI version; 0 when it has none or it is switched off."""
    calls: tuple[int, int, int] | None = LL_CALLS.get(platform.machine())
    if calls is None:
        return 0
    libc: ctypes.CDLL = _libc()
    libc.syscall.restype = ctypes.c_long
    abi: int = libc.syscall(
        ctypes.c_long(calls[0]), None, ctypes.c_size_t(0), ctypes.c_uint32(LL_VERSION)
    )
    return max(abi, 0)


def landlock_apply(dirs: list[Path], files: list[str]) -> None:
    """Restrict this process (and what it starts) to writing only under `dirs` and
    to `files`, with no TCP connect or bind (needs Landlock ABI 4 or newer); sets
    no_new_privs; raises OSError when the kernel refuses."""
    if sys.platform != "linux":
        raise OSError(0, "Landlock is Linux only")
    calls: tuple[int, int, int] = LL_CALLS[platform.machine()]
    libc: ctypes.CDLL = _libc()
    libc.syscall.restype = ctypes.c_long
    file_rights: int = FS_WRITE_FILE | FS_TRUNCATE
    tree: int = file_rights | FS_TREE | FS_REFER
    attr: _RulesetAttr = _RulesetAttr(tree, NET_TCP)
    fd: int = _check(libc.syscall(
        ctypes.c_long(calls[0]), ctypes.byref(attr),
        ctypes.c_size_t(ctypes.sizeof(attr)), ctypes.c_uint32(0),
    ), "landlock create_ruleset")
    try:
        for path, rights in [*((str(d), tree) for d in dirs),
                             *((f, file_rights) for f in files)]:
            if not os.path.exists(path):
                continue
            # pyrefly: ignore[missing-attribute] -- O_PATH is Linux's, as is Landlock
            pfd: int = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule: _PathBeneath = _PathBeneath(rights, pfd)
                _check(libc.syscall(
                    ctypes.c_long(calls[1]), ctypes.c_int(fd),
                    ctypes.c_int(LL_PATH_BENEATH), ctypes.byref(rule),
                    ctypes.c_uint32(0),
                ), f"landlock add_rule {path}")
            finally:
                os.close(pfd)
        _check(libc.prctl(ctypes.c_int(PR_SET_NO_NEW_PRIVS), ctypes.c_ulong(1),
                          ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)),
               "no_new_privs")
        _check(libc.syscall(ctypes.c_long(calls[2]), ctypes.c_int(fd),
                            ctypes.c_uint32(0)), "landlock restrict_self")
    finally:
        os.close(fd)


def seccomp_program(arch: int, socket_nr: int) -> list[tuple[int, int, int, int]]:
    """The BPF rows (code, jt, jf, k) of the socket filter; a jump goes to
    row + 1 + jt (or jf). Rows 12, 13, 14 return allow, EPERM and kill."""
    ld, jeq, jge, ret = 0x20, 0x15, 0x35, 0x06  # BPF_LD|W|ABS, JMP|JEQ|K, JGE, RET|K
    return [
        (ld, 0, 0, 4),  # 0: seccomp_data.arch
        (jeq, 0, 12, arch),  # 1: another ABI -> 14 kill
        (ld, 0, 0, 0),  # 2: seccomp_data.nr
        (jge, 10, 0, 0x40000000),  # 3: an x32 call -> 14 kill
        (jeq, 8, 0, IO_URING[0]),  # 4: -> 13 EPERM
        (jeq, 7, 0, IO_URING[1]),  # 5: -> 13 EPERM
        (jeq, 6, 0, IO_URING[2]),  # 6: -> 13 EPERM
        (jeq, 0, 4, socket_nr),  # 7: not socket -> 12 allow
        (ld, 0, 0, 16),  # 8: args[0], its low 32 bits (the domain is an int)
        (jeq, 0, 3, AF_NETLINK),  # 9: not netlink -> 13 EPERM
        (ld, 0, 0, 32),  # 10: args[2], its low 32 bits (the protocol)
        (jeq, 0, 1, NETLINK_ROUTE),  # 11: route -> 12 allow, else 13 EPERM
        (ret, 0, 0, RET_ALLOW),  # 12
        (ret, 0, 0, RET_EPERM),  # 13
        (ret, 0, 0, RET_KILL),  # 14
    ]


def seccomp_apply() -> None:
    """Install the socket filter on this process (after no_new_privs); raises
    OSError when the kernel refuses."""
    arch, nr = SECCOMP_ARCH[platform.machine()]
    rows: list[tuple[int, int, int, int]] = seccomp_program(arch, nr)
    prog: ctypes.Array[_SockFilter] = (_SockFilter * len(rows))(
        *(_SockFilter(*r) for r in rows)
    )
    fprog: _SockFprog = _SockFprog(
        len(rows), ctypes.cast(prog, ctypes.POINTER(_SockFilter))
    )
    libc: ctypes.CDLL = _libc()
    _check(libc.prctl(ctypes.c_int(PR_SET_SECCOMP), ctypes.c_ulong(SECCOMP_MODE_FILTER),
                      ctypes.byref(fprog), ctypes.c_ulong(0), ctypes.c_ulong(0)),
           "seccomp")


def _linux_prep(dirs: list[Path], files: list[str]) -> None:
    """The forked child's sandbox: Landlock, then the seccomp filter."""
    landlock_apply(dirs, files)
    seccomp_apply()


def _check_linux() -> None:
    """Refuses a kernel that cannot deny writes and the network."""
    abi: int = landlock_abi()
    if abi < 1:
        raise Refused("Landlock is not available (kernel without it, switched "
                      "off, or a sandbox that blocks it)")
    if abi < LL_MIN:
        raise Refused(f"Landlock ABI {abi} cannot deny the network (needs ABI "
                      f"{LL_MIN}, Linux 6.7 or newer)")
    if platform.machine() not in SECCOMP_ARCH:
        raise Refused(f"no socket filter for {platform.machine()}")


# ---- one run ------------------------------------------------------------------------


def _restore_pointer(git: Path, before: bytes) -> bool:
    """Put the worktree's .git pointer back when the run changed it (Landlock cannot
    keep one file of the worktree read-only; the lead's git reads it); True if so.
    The write creates a new file and never follows a link (DB-278): a process of the
    run that outlived it may put one at .git between the removal and the write."""
    if git.is_file() and not git.is_symlink() and git.read_bytes() == before:
        return False
    flags: int = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for _ in range(3):
        if git.is_dir() and not git.is_symlink():
            shutil.rmtree(git)
        elif os.path.lexists(git):
            os.unlink(git)
        try:
            fd: int = os.open(git, flags, 0o644)
        except FileExistsError:  # put back in the meantime: remove it again
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(before)
        return True
    raise OSError(f"{git} keeps changing: a process of the run still runs")


def _sandbox(cmd: list[str], top: Path | None, temps: list[Path],
             scratch: Path) -> tuple[list[str], Callable[[], None] | None]:
    """The argv to start and the child's preparation; Refused when no sandbox can
    be applied here."""
    if sys.platform == "darwin":
        return _mac_sandbox(cmd, top, temps, scratch), None
    _check_system()
    _check_linux()
    return cmd, functools.partial(
        _linux_prep, [*([] if top is None else [top]), *temps], list(DEV_LINUX)
    )


def _check_system() -> None:
    """Refuses a system that rk has no sandbox for."""
    if sys.platform not in ("darwin", "linux"):
        raise Refused(f"no OS sandbox for {sys.platform} yet (macOS and Linux only)")


def _environment(scratch: Path, temp_only: bool) -> dict[str, str]:
    """The environment of the run: its temp folder and the caches in it, whose folders
    are made here. rk's cache in there has a link to what rk told this computer's user
    (core.merge.untold), so that the run does not tell it again; the sandbox lets it
    read there and not write."""
    from research_kit.scripts.ledger import core  # only here: this file runs alone too

    env: dict[str, str] = dict(os.environ, TMPDIR=str(scratch))
    cache: Path | None = core.model.cache_folder()
    for var, _ in TEMP_ONLY_VARS:  # an exported one may name a folder outside
        env.pop(var, None)
    for var, sub in CACHE_VARS + (TEMP_ONLY_VARS if temp_only else ()):
        (scratch / sub).mkdir()
        env[var] = str(scratch / sub)
    if cache is not None:
        own: Path = Path(env["XDG_CACHE_HOME"]) / cache.name
        own.mkdir()
        (own / "told").symlink_to(cache / "told")
    return env


def _wait(proc: subprocess.Popen[bytes], own_session: bool) -> int:
    """The exit code of `proc`, waited for after Ctrl-C too: one in a session of its
    own gets that signal from here."""
    try:
        return proc.wait()
    except KeyboardInterrupt:
        if own_session:
            os.killpg(proc.pid, signal.SIGINT)
        return proc.wait()


def _put_back(git: Path, before: bytes) -> bool:
    """`_restore_pointer` with its line on stderr; True too when it failed."""
    try:
        if not _restore_pointer(git, before):
            return False
        print("rk run: the command changed the worktree's .git pointer; rk put "
              "it back.", file=sys.stderr)
    except OSError as e:  # one line, never a traceback (crit1 M5)
        print(f"rk run: cannot put the worktree's .git pointer back ({e}); tell "
              "the lead.", file=sys.stderr)
    return True


def run(cmd: list[str], top: Path | None, temps: list[Path],
        cwd: str | None = None) -> int:
    """Run `cmd` in `cwd` (default: the current folder), writing only under `top`
    (None: no task worktree, a temp-only run with a notice line, D-573) and
    `temps`; its exit code (128 + n for signal n). Raises Refused before anything
    runs."""
    git: Path | None = None if top is None else top / ".git"
    try:
        before: bytes = b"" if git is None else git.read_bytes()
        scratch: Path = Path(tempfile.mkdtemp(
            prefix="rk-run-", dir=str(temps[0]) if temps else None
        ))
    except OSError as e:  # crit1 M5: one line, never a traceback
        raise Refused(f"cannot prepare the run ({e})") from e
    try:
        argv, prep = _sandbox(cmd, top, temps, scratch)
        env: dict[str, str] = _environment(scratch, top is None)
    except (Refused, OSError) as e:
        shutil.rmtree(scratch, ignore_errors=True)
        if isinstance(e, Refused):
            raise
        raise Refused(f"cannot prepare the run ({e})") from e
    # a terminal: a new session, so the command cannot push keystrokes into it
    # (TIOCSTI); without one keep the group, so a harness's kill reaches it
    tty: bool = any(os.isatty(f) for f in (0, 1, 2))
    try:
        try:
            proc: subprocess.Popen[bytes] = subprocess.Popen(
                argv, cwd=cwd, env=env, preexec_fn=prep, start_new_session=tty
            )
        except subprocess.SubprocessError as e:  # prep raised in the child
            raise Refused(f"the Linux sandbox could not be applied ({e})") from e
        except OSError as e:
            print(f"rk run: {cmd[0]}: {e.strerror}", file=sys.stderr)
            return 127
        if top is None:  # crit5 m1: once the sandbox stands, never before a refusal
            print(TEMP_ONLY, file=sys.stderr, flush=True)
        rc: int = _wait(proc, tty)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if git is not None and _put_back(git, before):
        rc = rc or 1
    return 128 - rc if rc < 0 else rc


# ---- rk run -------------------------------------------------------------------------


def _named_worktree(where: str) -> Path:
    """The task worktree around `where`, the folder -C names (its real path); refuses
    any other folder."""
    if not os.path.isdir(where):
        raise Refused("the -C path is not a folder" if os.path.exists(where)
                      else "the -C folder does not exist")
    return task_worktree(where, "the -C folder")


def _worktree_here() -> Path | None:
    """The task worktree around the current folder; None (a temp-only run, D-573)
    without one."""
    try:
        return task_worktree(os.getcwd())
    except Refused:
        return None


def main(argv: list[str], off: Callable[[Path], bool] | None = None) -> int:
    """`rk run <argv>`; `off` (rk.py's core.config.sandbox_off) says whether the user
    switched it off for the repo around a folder."""
    if argv[:1] in (["-h"], ["--help"]):
        print(f"{USAGE}\n\n{__doc__}")
        return 0
    where: str | None = None  # DB-277: -C <dir>
    if argv[:1] == ["-C"] and len(argv) > 1:
        where, argv = argv[1], argv[2:]
    if argv[:1] != ["--"] or len(argv) < 2:
        print(USAGE, file=sys.stderr)
        return 2
    if off is not None and off(Path(where or os.getcwd())):
        print(SWITCHED_OFF, file=sys.stderr)
        return REFUSED
    try:
        _check_system()
        top: Path | None
        if where is None:
            top = _worktree_here()
        else:  # crit3 F2: resolved once, so the folder checked is the one started in
            where = os.path.realpath(where)
            top = _named_worktree(where)
        return run(argv[1:], top, temp_roots(), where)
    except Refused as e:
        print(f"rk run: {e}; hand the line to the lead as a plain line.",
              file=sys.stderr)
        return REFUSED
