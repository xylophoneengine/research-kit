#!/usr/bin/env python3
"""Suite for rk run (sandbox.py, DB-254, D-541, D-542). Run: python3 -I
test_sandbox.py (PASS/FAIL per test). On macOS it uses /usr/bin/sandbox-exec, on
Linux the kernel's Landlock; elsewhere only the tests in ON_ANY_OS run (the
refusals), each other one gives a SKIP line.

The test repos live in a temp folder, which rk run lets a command write to; the
tests that check a denied write therefore call sandbox.run with no temp folders,
so only the worktree is writable there (a temp-only run gets one folder of its own
as its temp folder)."""

from __future__ import annotations

import contextlib
import ctypes
import functools
import importlib.util
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from datetime import datetime, timedelta
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402

RK: Path = stand.SCRIPTS / "rk.py"
PY: str = sys.executable
SANDBOXED: bool = sys.platform in ("darwin", "linux")
TMP: Path = Path(tempfile.mkdtemp(prefix="test_sandbox-"))
# every later temp folder of this run, a child's too (uv's lock file), lies in TMP
os.environ["TMPDIR"] = tempfile.tempdir = str(TMP)
GIT_ENV: dict[str, str] = dict(
    os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
    GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
    GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid",
)


def load(name: str, file: str) -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sb: ModuleType = load("sandbox_t", "agents/sandbox.py")
load("hook_t", "hook/main.py")  # it makes the package research_kit known
guard_commit: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.commit"
)
team: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.team")
project_config: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.config"
)


def git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, text=True,
                          capture_output=True)


def worktree() -> tuple[Path, Path, Path]:
    """(main checkout, linked worktree, an outside folder), real paths, in a new
    temp folder."""
    base: Path = Path(os.path.realpath(tempfile.mkdtemp(prefix="rkrun-")))
    main: Path = base / "main"
    main.mkdir()
    assert git(["init", "-q"], main).returncode == 0
    assert git(["commit", "-q", "--allow-empty", "-m", "i"], main).returncode == 0
    wt: Path = base / "wt"
    p: subprocess.CompletedProcess[str] = git(
        ["worktree", "add", "-q", str(wt), "-b", "t/T-1"], main
    )
    assert p.returncode == 0, p.stderr
    out: Path = base / "outside"
    out.mkdir()
    return main, wt, out


def add_worktree(main: Path, path: Path, args: list[str]) -> Path:
    """One more linked worktree of `main` at `path` (git worktree add `args`)."""
    p: subprocess.CompletedProcess[str] = git(
        ["worktree", "add", "-q", str(path), *args], main
    )
    assert p.returncode == 0, p.stderr
    return path


def rk_run(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """`rk run <args>` through this folder's rk.py."""
    return subprocess.run([PY, "-I", str(RK), "run", *args], cwd=cwd,
                          text=True, capture_output=True)


def write(path: Path) -> list[str]:
    return [PY, "-c", f"open({str(path)!r}, 'w').write('x')"]


def main_in(cwd: Path, args: list[str], temps: list[Path]) -> tuple[int, str]:
    """sb.main(args) (rk run's entry) in `cwd` with `temps` as the temp roots, so a
    test folder (itself under a temp root) is no temp folder; (exit code, stderr
    rk run printed)."""
    here: str = os.getcwd()
    roots: Callable[[], list[Path]] = sb.temp_roots
    err: io.StringIO = io.StringIO()

    def given() -> list[Path]:
        return temps

    try:
        os.chdir(cwd)
        sb.temp_roots = given
        with contextlib.redirect_stderr(err):
            rc: int = sb.main(args)
    finally:
        os.chdir(here)
        sb.temp_roots = roots
    return rc, err.getvalue()


def test_refuses_on_other_os() -> None:
    """D-692: on Windows rk run refuses with one line and 126, starting nothing."""
    main, wt, out = worktree()
    real: str = sys.platform
    try:
        sys.platform = "win32"
        assert sb.main(["--", "true"]) == sb.REFUSED
        for args in ([], ["-C", str(wt)]):
            assert main_in(wt, [*args, "--", *write(wt / "no.txt")], []) == (
                126, "rk run: no OS sandbox for win32 yet (macOS and Linux only); "
                "hand the line to the lead as a plain line.\n"
            ), args
    finally:
        sys.platform = real
    assert not (wt / "no.txt").exists()
    abi: Callable[[], int] = sb.landlock_abi  # D-552: below 4 the network is open
    try:
        sb.landlock_abi = lambda: 3
        sb._check_linux()
    except sb.Refused:
        pass
    else:
        raise AssertionError("Landlock ABI 3 taken")
    finally:
        sb.landlock_abi = abi


def test_temp_only_run_outside_a_task_worktree() -> None:
    """D-573: without -C, a folder that is no task worktree (the main checkout, a
    plain folder, a git folder) gets a temp-only run: one notice line, the
    command runs there, cannot write there (crit5 m3) and its exit code passes
    through; another OS refuses."""
    main, wt, out = worktree()
    tmp: Path = out.parent / "tmp"
    tmp.mkdir()
    code: str = (
        "import os, tempfile; open(os.path.join(tempfile.gettempdir(), 'f'), 'w')"
        ".write('x'); print(os.getcwd())"
    )
    assert "your task worktree" in sb.TEMP_ONLY, sb.TEMP_ONLY  # crit5 B1
    for cwd in (main, out, main / ".git"):
        p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], cwd)
        if not SANDBOXED:
            assert p.returncode == sb.REFUSED, (cwd, p)
            assert len(p.stderr.strip().splitlines()) == 1, p.stderr
            continue
        assert p.returncode == 0, (cwd, p)
        assert p.stderr.splitlines() == [sb.TEMP_ONLY], p.stderr
        assert p.stdout.strip() == str(cwd), p.stdout
        rc, err = main_in(cwd, ["--", *write(cwd / "no.txt")], [tmp])
        assert rc != 0 and not (cwd / "no.txt").exists(), (cwd, rc, err)
        assert err.splitlines() == [sb.TEMP_ONLY], err
    if SANDBOXED:
        assert rk_run(["--", PY, "-c", "raise SystemExit(7)"], out).returncode == 7


def test_only_a_worktree_on_a_task_branch_runs() -> None:
    """D-563: rk run -C refuses a worktree whose branch does not start with t/ (the
    lead's dev worktree) and a detached one; without -C such a folder gets a
    temp-only run (D-573); one on t/x runs with or without -C."""
    main, wt, out = worktree()
    tmp: Path = out.parent / "tmp"
    tmp.mkdir()
    ok: Path = add_worktree(main, wt.parent / "ok", ["-b", "t/x"])
    assert sb.task_worktree(str(ok)) == ok
    (out / "other").mkdir()  # a .git file that names the worktree of another folder
    (out / "other" / ".git").write_text(f"gitdir: {main}/.git/worktrees/ok\n")
    around: Path = out / "around"  # a worktree around its own main repository
    held: Path = around / "inner" / ".git" / "worktrees" / "x"
    held.mkdir(parents=True)
    (held / "gitdir").write_text(f"{around / '.git'}\n")
    (held / "HEAD").write_text("ref: refs/heads/t/x\n")
    (around / ".git").write_text(f"gitdir: {held}\n")
    main_one: Path = out / "worktrees"  # a main checkout that is dressed up as one
    (main_one / ".git").mkdir(parents=True)
    (main_one / ".git" / "gitdir").write_text(f"{main_one / '.git'}\n")
    (main_one / ".git" / "HEAD").write_text("ref: refs/heads/t/x\n")
    for fake in (out / "other", around, main_one):
        try:
            sb.task_worktree(str(fake))
        except sb.Refused:
            continue
        raise AssertionError(f"{fake.name} taken for a task worktree")
    for name, args in (("dev", ["-b", "dev"]), ("det", ["--detach"])):
        path: Path = add_worktree(main, wt.parent / name, args)
        try:
            sb.task_worktree(str(path))
        except sb.Refused as e:
            assert "not on a task branch t/<T-id>" in str(e), e
        else:
            raise AssertionError(f"{name} taken for a task worktree")
        p: subprocess.CompletedProcess[str] = rk_run(
            ["-C", str(path), "--", *write(path / "no.txt")], out
        )
        assert p.returncode == sb.REFUSED, (name, p)
        assert len(p.stderr.strip().splitlines()) == 1, p.stderr
        assert not SANDBOXED or "not on a task branch t/<T-id>" in p.stderr, p
        assert not (path / "no.txt").exists()
        if SANDBOXED:
            p = rk_run(["--", PY, "-c", "pass"], path)
            assert p.returncode == 0 and p.stderr.splitlines() == [sb.TEMP_ONLY], p
            rc, err = main_in(path, ["--", *write(path / "no.txt")], [tmp])
            assert rc != 0 and not (path / "no.txt").exists(), (name, rc, err)
    if not SANDBOXED:
        return
    for cwd, dash_c in ((ok, []), (out, ["-C", str(ok)])):
        p = rk_run([*dash_c, "--", PY, "-c", "open('y.txt', 'a').write('x')"], cwd)
        assert p.returncode == 0, p
    assert (ok / "y.txt").read_text() == "xx"


def test_writes_only_inside_the_worktree() -> None:
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    assert sb.run(write(wt / "in.txt"), wt, [], str(wt)) == 0
    assert (wt / "in.txt").read_text() == "x"
    assert sb.run(write(out / "out.txt"), wt, [], str(wt)) != 0
    assert not (out / "out.txt").exists()
    assert sb.run(write(main / "m.txt"), wt, [], str(wt)) != 0
    assert not (main / "m.txt").exists()
    # a shell redirect and a delete outside are refused as well
    (out / "keep.txt").write_text("k")
    assert sb.run(["/bin/sh", "-c", f"echo y > '{out / 'keep.txt'}'"], wt, [],
                  str(wt)) != 0
    assert sb.run(["/bin/rm", "-f", str(out / "keep.txt")], wt, [], str(wt)) != 0
    assert (out / "keep.txt").read_text() == "k"


def test_git_pointer_stays() -> None:
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    before: bytes = (wt / ".git").read_bytes()
    code: str = "open('.git', 'w').write('gitdir: /nowhere\\n')"
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], wt)
    assert p.returncode != 0, p
    assert (wt / ".git").read_bytes() == before
    gone: subprocess.CompletedProcess[str] = rk_run(
        ["--", "/bin/sh", "-c", "rm -f .git; mkdir .git"], wt
    )
    assert gone.returncode != 0, gone
    assert (wt / ".git").is_file() and (wt / ".git").read_bytes() == before


def test_pointer_restore_never_follows_a_link() -> None:
    """DB-278: a process of the run that outlived it puts a link at .git between
    rk's removal and its write; the unsandboxed write must not follow it."""
    d: Path = Path(tempfile.mkdtemp())
    ptr: Path = d / ".git"
    ptr.write_bytes(b"gitdir: /nowhere\n")
    outside: Path = d / "outside"
    outside.write_bytes(b"keep\n")
    fired: list[bool] = []
    real_os: Callable[..., None] = os.unlink
    real_path: Callable[..., None] = Path.unlink

    def plant() -> None:
        if not fired and not os.path.lexists(ptr):
            fired.append(True)
            os.symlink(outside, ptr)

    def os_unlink(p: object, *a: object, **k: object) -> None:
        real_os(p, *a, **k)
        plant()

    def path_unlink(self: Path, *a: object, **k: object) -> None:
        real_path(self, *a, **k)
        plant()

    setattr(os, "unlink", os_unlink)
    setattr(Path, "unlink", path_unlink)
    try:
        assert sb._restore_pointer(ptr, b"gitdir: /real\n") is True
    finally:
        setattr(os, "unlink", real_os)
        setattr(Path, "unlink", real_path)
    assert fired, "the race was not staged"
    assert outside.read_bytes() == b"keep\n", "the write followed the link"
    assert not ptr.is_symlink() and ptr.read_bytes() == b"gitdir: /real\n"
    # a link that comes back every time: an error, still no write outside
    ptr.write_bytes(b"changed\n")

    def always(p: object, *a: object, **k: object) -> None:
        real_os(p, *a, **k)
        os.symlink(outside, ptr)

    setattr(os, "unlink", always)
    try:
        sb._restore_pointer(ptr, b"gitdir: /real\n")
        raise AssertionError("no error while the link kept coming back")
    except OSError as e:
        assert "keeps changing" in str(e), e
    finally:
        setattr(os, "unlink", real_os)
    assert outside.read_bytes() == b"keep\n", "the write followed the link"


def test_cache_variables_point_to_a_run_folder() -> None:
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    names: list[str] = ["TMPDIR", *(v for v, _ in sb.CACHE_VARS)]
    code: str = (
        "import json, os; names = " + repr(names) + "; json.dump({n: "
        "[os.environ.get(n, ''), os.path.isdir(os.environ.get(n, ''))] for n in "
        "names}, open('env.json', 'w'))"
    )
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], wt)
    assert p.returncode == 0, p.stderr
    seen: dict[str, list[object]] = json.loads((wt / "env.json").read_text())
    run_dir: str = str(seen["TMPDIR"][0])
    roots: list[str] = [str(t) for t in sb.temp_roots()]
    assert os.path.basename(run_dir).startswith("rk-run-")
    assert os.path.dirname(run_dir) in roots, (run_dir, roots)
    for n in names:
        value, isdir = seen[n]
        assert isdir is True and str(value).startswith(run_dir), (n, value)
    assert not os.path.exists(run_dir), "the run folder outlived the run"


def test_exit_codes() -> None:
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    assert rk_run(["--", PY, "-c", "raise SystemExit(7)"], wt).returncode == 7
    kill: str = "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    assert rk_run(["--", PY, "-c", kill], wt).returncode == 137
    missing: subprocess.CompletedProcess[str] = rk_run(
        ["--", "rk-no-such-command-xyz"], wt
    )
    assert missing.returncode in (71, 127), missing  # sandbox-exec says 71


def test_network_is_blocked() -> None:
    """D-552 (crit1 R2-1): no TCP connect or UDP send, not even to a listener on
    127.0.0.1 (ssh to a VM, a daemon's port); on Linux Landlock alone denies the
    TCP connect too (the seccomp filter stops the socket before it)."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    srv: socket.socket = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(0.5)
    port: str = str(srv.getsockname()[1])
    tcp: str = (
        "import socket, sys; socket.create_connection(('127.0.0.1', int(sys.argv[1])))"
    )
    udp: str = (
        "import socket, sys; socket.socket(socket.AF_INET, socket.SOCK_DGRAM)"
        ".sendto(b'x', ('127.0.0.1', int(sys.argv[1])))"
    )
    try:
        for cwd, code in ((wt, tcp), (wt, udp), (out, tcp)):  # out: temp-only (D-573)
            p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code, port],
                                                         cwd)
            assert p.returncode != 0 and "PermissionError" in p.stderr, p
        if sys.platform == "linux":
            q: subprocess.CompletedProcess[str] = subprocess.run(
                [PY, "-c", tcp, port], text=True, capture_output=True,
                preexec_fn=functools.partial(sb.landlock_apply, [wt], []),
            )
            assert q.returncode != 0 and "PermissionError" in q.stderr, q
        try:
            srv.accept()
            raise AssertionError("a sandboxed child reached the TCP listener")
        except socket.timeout:
            pass
    finally:
        srv.close()


def test_no_launchctl_and_no_pmset_on_macos() -> None:
    """T-721: the two programs that change the user's Mac from inside do not start:
    `launchctl disable` switched off a background service for the next login. Asked
    with lines that only read."""
    if sys.platform != "darwin" or not SANDBOXED:
        return
    main, wt, out = worktree()
    for line in (["launchctl", "version"], ["pmset", "-g"],
                 ["/bin/sh", "-c", "launchctl version"]):
        for cwd in (wt, out):  # out: temp-only (D-573)
            p: subprocess.CompletedProcess[str] = rk_run(["--", *line], cwd)
            assert p.returncode != 0 and "not permitted" in p.stderr, (line, p)


def test_no_signal_to_a_program_outside_on_macos() -> None:  # T-661
    """A command under rk run ends its own children, never a program outside: a
    pkill in it would else reach every program of the user. The one outside here is a
    sleep of this test, named by its exact pid. Nor does it cut off a terminal outside
    (revoke), which ends what reads there: here a terminal this test opened."""
    if sys.platform != "darwin" or not SANDBOXED:
        return
    main, wt, out = worktree()
    code: str = (
        "import os, signal, subprocess, sys\n"
        "own = subprocess.Popen(['/bin/sleep', '60'], start_new_session=True)\n"
        "os.killpg(own.pid, signal.SIGTERM)\n"
        "print('own', own.wait())\n"
        "try:\n"
        "    os.kill(int(sys.argv[1]), signal.SIGTERM)\n"
        "except PermissionError:\n"
        "    print('outside refused')\n"
        "import ctypes\n"
        "print('revoke', ctypes.CDLL(None).revoke(sys.argv[2].encode()))\n"
    )
    ours, theirs = os.openpty()
    outside: subprocess.Popen[bytes] = subprocess.Popen(["/bin/sleep", "600"])
    try:
        p: subprocess.CompletedProcess[str] = rk_run(
            ["--", PY, "-c", code, str(outside.pid), os.ttyname(theirs)], wt
        )
        assert p.stdout.split("\n")[:3] == [
            "own -15", "outside refused", "revoke -1"
        ], p
        assert outside.poll() is None, "the program outside was ended"
    finally:
        outside.kill()
        outside.wait()
        os.close(ours)
        os.close(theirs)


def test_guard_passes_one_rk_run_line_only() -> None:
    """D-309: a single rk run line goes to the normal permission check; a compound
    line or a redirect around it, and the same command without rk run, are
    refused as before."""
    repo: str = os.path.realpath(tempfile.mkdtemp(prefix="rkrun-guard-"))
    passes: list[str] = [
        "rk run -- python3 scripts/make_plot.py",
        "rk run -- sh -c 'python3 a.py > out/plot.png'",
        "rk run -- python3 scripts/make_plot.py 2>&1 | tail -5",  # D-546
        # DB-281: refused reads, as the refusal text tells (D-573)
        "rk run -- sh -c 'cat a.txt; git log --oneline | sed -n 1,5p'",
        "rk run -- sh -c 'git -C /tmp/x log && python3 -m json.tool f.json'",
    ]
    refused: list[str] = [
        "python3 scripts/make_plot.py",
        "rk run -- python3 a.py; rm -rf b",
        "rk run -- python3 a.py && git commit -m x",
        "rk run -- python3 a.py > /etc/x",
        "rk run -- python3 $(cat cmd)",
        "PYTHONPATH=src rk run -- python3 -m pytest",  # crit1 M3
    ]
    for cmd in passes:
        assert team.why(cmd, repo, repo) == "", cmd
    for cmd in refused:
        assert team.why(cmd, repo, repo), cmd


# ---- D-692: "sandbox": "off" in the main checkout's pm/config.json ----------------

OFF: str = '{"pm": "tracked", "sandbox": "off"}'
ON: tuple[str, ...] = (  # "" = no file; the last is no JSON object
    "", '{"pm": "tracked"}', '{"sandbox": "on"}', '{"sandbox": "OFF"}',
    '{"sandbox": false}', '{"sandbox": ["off"]}', '{"sandbox": "off"', '["off"]',
)


def ledger_repo(tracked: bool) -> tuple[Path, Path, Path]:
    """`worktree()` with a ledger in the main checkout; `tracked`: pm/ is in git, so
    the worktree has a copy of it."""
    main, wt, out = worktree()
    (main / "pm").mkdir()
    (main / "pm" / "ledger.jsonl").write_text("")
    if tracked:
        assert git(["add", "pm"], main).returncode == 0
        assert git(["commit", "-q", "-m", "pm"], main).returncode == 0
        branch: str = git(["branch", "--show-current"], main).stdout.strip()
        assert git(["merge", "-q", branch], wt).returncode == 0
    assert (wt / "pm" / "ledger.jsonl").is_file() == tracked
    return main, wt, out


def config(top: Path, text: str) -> None:
    """`text` as the pm/config.json under `top`; "" takes the file away."""
    path: Path = top / "pm" / "config.json"
    path.unlink(missing_ok=True)
    if text:
        path.write_text(text)


def guard(cwd: Path, tool: str, inp: dict[str, str], agent: str = "a1",
          harness: str = "") -> str:
    """What `rk hook pre-tool` says to a call in `cwd`, of a teammate or (`agent`
    "") of the lead: "<decision>: <reason>", "" for no opinion."""
    env: dict[str, str] = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "RK_"))
    }
    env.update(HOME=str(TMP), XDG_CACHE_HOME=str(TMP / "cache"), RK_RECALL="off")
    env.update({"RK_HARNESS": harness} if harness else {})
    data: dict[str, object] = {"tool_name": tool, "tool_input": inp, "cwd": str(cwd)}
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [PY, "-I", str(RK), "hook", "pre-tool"], cwd=cwd, env=env,
        input=json.dumps({**data, "agent_id": agent} if agent else data), text=True,
        capture_output=True,
    )
    assert p.returncode == 0 and not p.stderr, p
    said: dict[str, str] = (
        json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else {}
    )
    if "permissionDecision" not in said:
        return ""
    return f"{said['permissionDecision']}: {said['permissionDecisionReason']}"


def test_switched_off_rk_run_starts_nothing() -> None:
    """Off: exit 126 and one line that names the file, on any system, with -C, in the
    worktree and in the main checkout; the worktree's own copy of the file has no say,
    and any other value leaves the sandbox on."""
    for tracked in (True, False):
        main, wt, out = ledger_repo(tracked)
        made: Path = wt / "made.txt"
        config(main, OFF)
        for args, cwd in ((["-C", str(wt)], out), ([], wt), ([], main)):
            p: subprocess.CompletedProcess[str] = rk_run(
                [*args, "--", *write(made)], cwd
            )
            assert p.returncode == sb.REFUSED and not made.exists(), (args, cwd, p)
            (line,) = p.stderr.splitlines()
            assert "switched off" in line and "pm/config.json" in line, line
            assert "by itself" in line and "to the lead" not in line, line
        if not SANDBOXED:
            continue
        for text in ON:
            config(main, text)
            if tracked:
                config(wt, OFF)
            p = rk_run(["-C", str(wt), "--", *write(made)], out)
            assert p.returncode == 0 and made.exists(), (tracked, text, p)
            made.unlink()
        if tracked:  # no ledger in the main checkout: the copy still has no say
            (main / "pm" / "ledger.jsonl").unlink()
            p = rk_run(["-C", str(wt), "--", *write(made)], out)
            assert p.returncode == 0 and made.exists(), p
            shutil.copytree(wt / "pm", wt / "sub" / "pm")  # nor one further below
            assert not project_config.sandbox_off(wt / "sub")
            for text in ("", "word", "gitdir: /nowhere"):  # nor by a broken .git file
                (wt / ".git").write_text(text)
                assert not project_config.sandbox_off(wt), text


def test_switched_off_a_teammates_line_goes_to_the_tool() -> None:
    """Off: the guard has no opinion on a line it refuses only for being more than a
    read, a test or an rk command. On (any other value, or only the worktree's own
    copy says off) it refuses it."""
    lines: tuple[str, ...] = (
        "python3 plot.py", "cat a.txt > b.txt", "cd sub && make", "sed -i s/a/b/ f",
        "echo $(date)", "uv run pytest | tee log",
    )
    for tracked in (True, False):
        main, wt, _ = ledger_repo(tracked)
        for cwd in (main, wt):
            config(main, OFF)
            for cmd in lines:
                said: str = guard(cwd, "Bash", {"command": cmd})
                assert said == "", (tracked, cwd, cmd, said)
            for text in ON:
                config(main, text)
                if tracked:
                    config(wt, OFF)
                said = guard(cwd, "Bash", {"command": lines[0]})
                assert said.startswith("deny: Hand it to the lead"), (cwd, text, said)


def test_switched_off_every_other_rule_holds() -> None:
    """Off: a teammate's delete, lost work, ledger write, waste.sh, unreadable line
    and ledger-only commit get the same refusal as on, and the lead's lines the same
    answer."""
    main, wt, _ = ledger_repo(True)
    (main / "f.txt").write_text("a")
    assert git(["add", "f.txt"], main).returncode == 0
    assert git(["commit", "-q", "-m", "f"], main).returncode == 0
    (main / "f.txt").write_text("b")
    kept: tuple[str, ...] = (
        "rm -rf build", "find . -name '*.pyc' -delete", "git clean -fd",
        "git reset --hard", "git stash drop", "git checkout -- f.txt",
        "git worktree remove ../wt", "git branch -D t/T-1", "rk teardown T-1 --run",
        "echo x > pm/ledger.jsonl", "sed -i s/a/b/ pm/STATUS.md",
        "bash waste.sh sr1 why f.txt", "echo 'open",
        "python3 -c 'import shutil; shutil.rmtree(\"x\")'",
        "rk commit T-1 --title x", "make && env rk commit none --title x",  # D-301
    )
    lead:tuple[str, ...] = (
        *kept, "python3 plot.py", "git push", "git commit -m x", "ls",
        "echo x > pm/config.json",
    )
    said: dict[str, list[str]] = {}
    for text in ("", OFF):
        config(main, text)
        said[text] = [guard(main, "Bash", {"command": c}) for c in kept] + [
            guard(main, "Bash", {"command": c}, agent="") for c in lead
        ]
        for tool, path in (("Edit", "ledger.jsonl"), ("Write", "STATUS.md")):
            said[text].append(guard(main, tool, {"file_path": str(main / "pm" / path)}))
    for cmd, one in zip(kept, said[OFF]):
        assert one.startswith("deny: "), (cmd, one)
        assert "read-only list" not in one, (cmd, one)
    assert all(x.startswith("deny: ") for x in said[OFF][-2:]), said[OFF][-2:]
    assert said[OFF] == said[""], [
        x for x in zip(said[""], said[OFF]) if x[0] != x[1]
    ]
    (main / "pm" / "ledger.jsonl").write_text("\n")  # a commit of the ledger alone
    assert git(["add", "pm/ledger.jsonl"], main).returncode == 0
    one = guard(main, "Bash", {"command": "git commit -m x"})
    assert one == f"deny: {guard_commit.COMMIT_DENY}", one


def test_a_teammate_never_writes_the_config() -> None:
    """The switch is the user's: a teammate's file tools never write pm/config.json,
    nor a worktree's .git file, through which rk finds the main checkout's (crit50
    F1); the refusal names the user, on or off. The lead's do. In the shell the
    teammate-line rule refuses it while the switch is on."""
    main, wt, out = ledger_repo(True)
    (out / "link.json").symlink_to(main / "pm" / "config.json")
    paths: tuple[Path, ...] = (
        main / "pm" / "config.json", main / "pm" / "x" / ".." / "Config.json",
        wt / "pm" / "config.json", out / "link.json", wt / ".git",
        wt / "pm" / ".." / ".GIT",
    )
    for text in ('{"pm": "tracked"}', OFF):
        config(main, text)
        for path in paths:
            for tool, key, harness in (
                ("Edit", "file_path", ""), ("Write", "file_path", ""),
                ("MultiEdit", "file_path", ""), ("edit", "filePath", "opencode"),
                ("write", "path", "opencode"),
            ):
                said: str = guard(wt, tool, {key: str(path)}, harness=harness)
                assert said.startswith("deny: ") and "the user" in said, (path, said)
                said = guard(wt, tool, {key: str(path)}, "", harness)
                assert said == "", (tool, path, said)
        patch: str = (
            "*** Begin Patch\n*** Update File: pm/config.json\n@@\n-a\n+b\n"
            "*** End Patch\n"
        )
        for one in (patch, patch.replace("pm/config.json", ".git")):
            for tool, harness in (("apply_patch", "codex"), ("patch", "opencode")):
                said = guard(wt, tool, {"command": one}, harness=harness)
                assert said.startswith("deny: ") and "the user" in said, (tool, said)
                assert guard(wt, tool, {"command": one}, "", harness) == "", tool
        other: str = str(main / "config.json")  # not rk's file
        assert guard(main, "Write", {"file_path": other}) == ""
    config(main, "")
    for cmd in ("echo x > pm/config.json", "cp /tmp/c.json pm/", "tee pm/config.json"):
        assert guard(main, "Bash", {"command": cmd}).startswith("deny: "), cmd
    (wt / ".git").write_text("gitdir: /x\0y/.git/worktrees/wt\n")  # crashed the hook
    assert guard(wt, "Bash", {"command": "git push"}).startswith("deny: ")


# the tests that run where rk run has no sandbox (Windows)
ON_ANY_OS: tuple[Callable[[], None], ...] = (
    test_refuses_on_other_os, test_temp_only_run_outside_a_task_worktree,
    test_guard_passes_one_rk_run_line_only,     test_switched_off_rk_run_starts_nothing,
    test_switched_off_a_teammates_line_goes_to_the_tool,
    test_switched_off_every_other_rule_holds,
)


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        if not SANDBOXED and fn not in ON_ANY_OS:
            print(f"SKIP {name}: needs macOS or Linux")
            continue
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            failed.append(name)
            print(f"FAIL {name}: {type(e).__name__}: {e}")
            if not isinstance(e, AssertionError):
                traceback.print_exc(limit=3, file=sys.stdout)
    if failed:
        print(f"{len(failed)} of {len(tests)} failed: {', '.join(failed)}")
        return 1
    print("all ok")
    return 0


if __name__ == "__main__":
    rc: int = 1
    try:
        rc = main()
    finally:  # a green run removes its one folder, any other keeps it (DB-297)
        if rc:
            print(f"test folder kept: {TMP}")
        else:  # Windows does not delete git's read-only object files
            shutil.rmtree(TMP, ignore_errors=os.name == "nt")
    sys.exit(rc)
