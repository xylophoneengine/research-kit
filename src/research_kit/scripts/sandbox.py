"""rk run -- <command> [args]: one command under an operating-system sandbox that
lets it write only inside the current task worktree (a linked git worktree) and the
temp folders (DB-254, D-541, D-542). Inside, any script may run; reads and the
network stay as they are.

macOS: /usr/bin/sandbox-exec with a profile that denies every write except there
(survey M1: allow by default, so any script runs; Apple Events and Launch Services
opens are denied, they start programs outside the sandbox). Linux: Landlock, applied
in the forked child before exec (handles only the write rights). Elsewhere, outside
a linked worktree, or where the sandbox cannot be applied (no Landlock, already
inside a sandbox that forbids another one: survey X1), rk run refuses with one line
and exit 126: the line goes to the lead as before (fail closed).

Paths come from the files and the system only, never from the caller's environment
(GIT_DIR, TMPDIR and HOME could name any folder). Caches that tools write under the
home folder go to a temp folder of this run (survey X2), removed after it.
Ceilings: metadata calls Landlock cannot restrict (chmod, chown, utime, xattr of the
user's files elsewhere); hard links into the worktree made before the run; a
background process the command leaves behind stays sandboxed but outlives the
.git pointer check."""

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
USAGE: str = "usage: rk run -- <command> [args]"
SANDBOX_EXEC: str = "/usr/bin/sandbox-exec"
CS_DARWIN_USER_TEMP_DIR: int = 65537  # confstr name: the user's temp folder
# survey X2: caches a tool would write under the home folder (the variable, the
# folder inside this run's temp folder)
CACHE_VARS: tuple[tuple[str, str], ...] = (
    ("XDG_CACHE_HOME", "cache"), ("MPLCONFIGDIR", "matplotlib"),
    ("PYTHONPYCACHEPREFIX", "pycache"), ("PIP_CACHE_DIR", "pip"),
)
DEV_FILES: tuple[str, ...] = ("/dev/null", "/dev/zero")
# macOS profile: later rules win, so the .git pointer's deny comes last
PROFILE: str = """(version 1)
(allow default)
(deny file-write*)
(allow file-write* (subpath (param "WT")) {temps} {devs})
(deny appleevent-send)
(deny lsopen)
(deny file-write* (literal (param "GIT")))
"""
# Landlock (include/uapi/linux/landlock.h); the calls are 444..446 on x86_64 and arm64
LL_CALLS: dict[str, tuple[int, int, int]] = {
    "x86_64": (444, 445, 446), "aarch64": (444, 445, 446), "arm64": (444, 445, 446),
}
LL_VERSION: int = 1  # LANDLOCK_CREATE_RULESET_VERSION
LL_PATH_BENEATH: int = 1  # LANDLOCK_RULE_PATH_BENEATH
PR_SET_NO_NEW_PRIVS: int = 38
FS_WRITE_FILE: int = 1 << 1
FS_TRUNCATE: int = 1 << 14  # ABI 3
FS_REFER: int = 1 << 13  # ABI 2
# remove dir, remove file, make char, dir, reg, sock, fifo, block, sym (ABI 1)
FS_TREE: int = sum(1 << b for b in (4, 5, 6, 7, 8, 9, 10, 11, 12))


class Refused(Exception):
    """rk run cannot sandbox this run; the message says why."""


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def task_worktree(cwd: str) -> Path:
    """The top folder of the linked git worktree that holds `cwd`, read from its
    `.git` pointer file and the back link in the main repo's git folder."""
    here: Path = Path(os.path.realpath(cwd))
    for d in (here, *here.parents):
        dot: Path = d / ".git"
        if not os.path.lexists(dot):
            continue
        if dot.is_symlink() or not dot.is_file():
            break
        text: str = dot.read_text(encoding="utf-8", errors="replace").strip()
        if not text.startswith("gitdir:"):
            break
        gd: Path = Path(os.path.realpath(d / text[len("gitdir:"):].strip()))
        back: Path = gd / "gitdir"
        if gd.parent.name != "worktrees" or not back.is_file():
            break
        link: str = back.read_text(encoding="utf-8", errors="replace").strip()
        if os.path.realpath(gd / link) != str(dot):
            break
        common: Path = Path(os.path.realpath(gd.parent.parent))
        if d == common or d in common.parents:
            raise Refused("the worktree holds the main repository")
        if str(d) in ("/", _home()):
            raise Refused("the worktree is the home or root folder")
        return d
    raise Refused("the current folder is not inside a linked git worktree")


def _home() -> str:
    import pwd  # POSIX only; rk run refuses elsewhere first
    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def temp_roots() -> list[Path]:
    """The system's temp folders, real paths, from the system (not TMPDIR)."""
    names: list[str] = ["/tmp", "/var/tmp"]
    if sys.platform == "darwin":
        names.insert(0, os.confstr(CS_DARWIN_USER_TEMP_DIR) or "/tmp")
    else:
        names.append("/dev/shm")
    out: list[Path] = []
    for n in names:
        p: Path = Path(os.path.realpath(n))
        if p.is_dir() and p not in out:
            out.append(p)
    return out


def mac_argv(top: Path, temps: list[Path], cmd: list[str]) -> list[str]:
    """sandbox-exec's argv for `cmd`: writes only under `top` and `temps`, never to
    the worktree's .git pointer."""
    params: list[str] = ["-D", f"WT={top}", "-D", f"GIT={top / '.git'}"]
    rules: list[str] = []
    for i, t in enumerate(temps):
        params += ["-D", f"T{i}={t}"]
        rules.append(f'(subpath (param "T{i}"))')
    devs: str = " ".join(f'(literal "{d}")' for d in DEV_FILES)
    profile: str = PROFILE.format(temps=" ".join(rules), devs=devs)
    return [SANDBOX_EXEC, "-p", profile, *params, "--", *cmd]


def _libc() -> ctypes.CDLL:
    return ctypes.CDLL(None, use_errno=True)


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


def landlock_apply(abi: int, dirs: list[Path], files: list[str]) -> None:
    """Restrict this process (and what it starts) to writing only under `dirs` and
    to `files` (Landlock ABI `abi`); raises OSError when the kernel refuses."""
    if sys.platform != "linux":
        raise OSError(0, "Landlock is Linux only")
    calls: tuple[int, int, int] = LL_CALLS[platform.machine()]
    libc: ctypes.CDLL = _libc()
    libc.syscall.restype = ctypes.c_long
    file_rights: int = FS_WRITE_FILE | (FS_TRUNCATE if abi >= 3 else 0)
    tree: int = file_rights | FS_TREE | (FS_REFER if abi >= 2 else 0)

    def check(rc: int, what: str) -> int:
        if rc < 0:
            err: int = ctypes.get_errno()
            raise OSError(err, f"landlock {what}: {os.strerror(err)}")
        return rc

    attr: _RulesetAttr = _RulesetAttr(tree)
    fd: int = check(libc.syscall(
        ctypes.c_long(calls[0]), ctypes.byref(attr),
        ctypes.c_size_t(ctypes.sizeof(attr)), ctypes.c_uint32(0),
    ), "create_ruleset")
    try:
        for path, rights in [*((str(d), tree) for d in dirs),
                             *((f, file_rights) for f in files)]:
            if not os.path.exists(path):
                continue
            pfd: int = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule: _PathBeneath = _PathBeneath(rights, pfd)
                check(libc.syscall(
                    ctypes.c_long(calls[1]), ctypes.c_int(fd),
                    ctypes.c_int(LL_PATH_BENEATH), ctypes.byref(rule),
                    ctypes.c_uint32(0),
                ), f"add_rule {path}")
            finally:
                os.close(pfd)
        check(libc.prctl(ctypes.c_int(PR_SET_NO_NEW_PRIVS), ctypes.c_ulong(1),
                         ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)),
              "no_new_privs")
        check(libc.syscall(ctypes.c_long(calls[2]), ctypes.c_int(fd),
                           ctypes.c_uint32(0)), "restrict_self")
    finally:
        os.close(fd)


def _restore_pointer(git: Path, before: bytes) -> bool:
    """Put the worktree's .git pointer back when the run changed it (Landlock cannot
    keep one file of the worktree read-only; the lead's git reads it); True if so."""
    if git.is_file() and not git.is_symlink() and git.read_bytes() == before:
        return False
    if git.is_dir() and not git.is_symlink():
        shutil.rmtree(git)
    elif os.path.lexists(git):
        git.unlink()
    git.write_bytes(before)
    return True


def run(cmd: list[str], top: Path, temps: list[Path], cwd: str | None = None) -> int:
    """Run `cmd` in `cwd` (default: the current folder), writing only under `top`
    and `temps`; its exit code (128 + n for signal n). Raises Refused before
    anything runs."""
    prep: Callable[[], None] | None = None
    argv: list[str] = cmd
    if sys.platform == "darwin":
        if not os.path.isfile(SANDBOX_EXEC):
            raise Refused(f"{SANDBOX_EXEC} is missing")
        probe: subprocess.CompletedProcess[bytes] = subprocess.run(
            mac_argv(top, temps, ["/usr/bin/true"]), capture_output=True
        )
        if probe.returncode != 0:  # X1: sandbox_apply fails inside another sandbox
            raise Refused("the macOS sandbox cannot be applied here (already inside "
                          "a sandbox?)")
        argv = mac_argv(top, temps, cmd)
    elif sys.platform == "linux":
        abi: int = landlock_abi()
        if abi < 1:
            raise Refused("Landlock is not available (kernel without it, switched "
                          "off, or a sandbox that blocks it)")
        prep = functools.partial(landlock_apply, abi, [top, *temps], list(DEV_FILES))
    else:
        raise Refused(f"no OS sandbox for {sys.platform} yet (macOS and Linux only)")
    git: Path = top / ".git"
    before: bytes = git.read_bytes()
    scratch: Path = Path(tempfile.mkdtemp(
        prefix="rk-run-", dir=str(temps[0]) if temps else None
    ))
    env: dict[str, str] = dict(os.environ, TMPDIR=str(scratch))
    for var, sub in CACHE_VARS:
        (scratch / sub).mkdir()
        env[var] = str(scratch / sub)
    # a terminal: a new session, so the command cannot push keystrokes into it
    # (TIOCSTI); without one keep the group, so a harness's kill reaches it
    tty: bool = any(os.isatty(f) for f in (0, 1, 2))
    try:
        try:
            proc: subprocess.Popen[bytes] = subprocess.Popen(
                argv, cwd=cwd, env=env, preexec_fn=prep, start_new_session=tty
            )
        except subprocess.SubprocessError as e:  # prep raised in the child
            raise Refused(f"the Landlock sandbox could not be applied ({e})") from e
        except OSError as e:
            print(f"rk run: {cmd[0]}: {e.strerror}", file=sys.stderr)
            return 127
        try:
            rc: int = proc.wait()
        except KeyboardInterrupt:
            if tty:
                os.killpg(proc.pid, signal.SIGINT)
            rc = proc.wait()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if _restore_pointer(git, before):
        print("rk run: the command changed the worktree's .git pointer; rk put it "
              "back.", file=sys.stderr)
        rc = rc or 1
    return 128 - rc if rc < 0 else rc


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(f"{USAGE}\n\n{__doc__}")
        return 0
    if argv[:1] != ["--"] or len(argv) < 2:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if sys.platform not in ("darwin", "linux"):
            raise Refused(
                f"no OS sandbox for {sys.platform} yet (macOS and Linux only)"
            )
        top: Path = task_worktree(os.getcwd())
        return run(argv[1:], top, temp_roots())
    except Refused as e:
        print(f"rk run: {e}; hand the line to the lead as a plain line.",
              file=sys.stderr)
        return REFUSED
