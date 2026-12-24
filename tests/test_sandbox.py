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


def test_usage() -> None:
    assert sb.main([]) == 2
    assert sb.main(["python3"]) == 2
    assert sb.main(["--"]) == 2
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [PY, "-I", str(RK), "run", "--help"], text=True,
        capture_output=True,
    )
    assert p.returncode == 0 and p.stdout.startswith(
        "usage: rk run [-C <task worktree>] [--who <name>] -- <command>"
    ), p
    for args in (["-C"], ["-C", "x"], ["-C", "x", "python3"], ["-C", "x", "--"]):
        assert sb.main(args) == 2, args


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


def test_temp_only_writes_only_to_temp() -> None:
    """D-573: a run with no task worktree (top None) writes only to its temp
    folders: not to the current folder, the main checkout or a task worktree."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    tmp: Path = out.parent / "tmp"
    tmp.mkdir()
    assert sb.run(write(tmp / "t.txt"), None, [tmp], str(out)) == 0
    assert (tmp / "t.txt").read_text() == "x"
    for target in (out / "o.txt", main / "m.txt", wt / "w.txt"):
        assert sb.run(write(target), None, [tmp], str(out)) != 0, target
        assert not target.exists(), target
    (out / "keep.txt").write_text("k")
    assert sb.run(["/bin/sh", "-c", "echo y > keep.txt"], None, [tmp], str(out)) != 0
    assert sb.run(["/bin/rm", "-f", "keep.txt"], None, [tmp], str(out)) != 0
    assert (out / "keep.txt").read_text() == "k"


def test_temp_only_refusal_is_one_line() -> None:
    """crit5 m1: a sandbox that fails in the child (Linux: Landlock or seccomp in
    preexec_fn; here staged on every OS) gives one refusal line and no temp-only
    notice before it; nothing runs."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()

    def fail() -> None:
        raise OSError(1, "staged sandbox failure")

    def staged(cmd: list[str], top: Path | None, temps: list[Path],
               scratch: Path) -> tuple[list[str], Callable[[], None]]:
        return cmd, fail

    real: Callable[..., tuple[list[str], Callable[[], None] | None]] = sb._sandbox
    sb._sandbox = staged
    try:
        rc, err = main_in(out, ["--", *write(out / "no.txt")], [out.parent])
    finally:
        sb._sandbox = real
    assert rc == sb.REFUSED, (rc, err)
    assert len(err.splitlines()) == 1 and "could not be applied" in err, err
    assert not (out / "no.txt").exists()


def test_dash_c_runs_in_the_named_worktree() -> None:
    """DB-277: -C <dir> finds the worktree from <dir> (absolute, or relative to the
    current folder) and runs the command there."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    (wt / "sub").mkdir()
    for cwd, where, made in ((out, str(wt), wt / "a.txt"),
                             (wt.parent, "wt", wt / "b.txt"),
                             (main, "../wt/sub", wt / "sub" / "c.txt")):
        p: subprocess.CompletedProcess[str] = rk_run(
            ["-C", where, "--", PY, "-c", f"open({made.name!r}, 'w').write('x')"],
            cwd,
        )
        assert p.returncode == 0, (cwd, where, p)
        assert made.read_text() == "x", made


def test_dash_c_refuses_what_is_no_task_worktree() -> None:
    """DB-277: -C to a plain folder, the main checkout, a fake worktree or a missing
    folder refuses with 126 and one line, before anything runs."""
    main, wt, out = worktree()
    (out / "fake").mkdir()
    (out / "fake" / ".git").write_text(
        f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n"
    )
    no_wt: str = "folder is not inside a linked git worktree (name the task"
    for where, says in ((out, no_wt), (main, no_wt), (out / "fake", no_wt),
                        (Path("/nowhere/wt"), "folder does not exist"),
                        (wt / ".git", "path is not a folder")):
        p: subprocess.CompletedProcess[str] = rk_run(
            ["-C", str(where), "--", *write(wt / "no.txt")], wt
        )
        assert p.returncode == sb.REFUSED, (where, p)
        assert p.stderr.startswith("rk run: ") and p.stderr.rstrip().endswith(
            "hand the line to the lead as a plain line."
        ), p.stderr
        assert len(p.stderr.strip().splitlines()) == 1, p.stderr
        assert not SANDBOXED or f"the -C {says}" in p.stderr, p.stderr
    assert not (wt / "no.txt").exists()


def test_only_a_worktree_on_a_task_branch_runs() -> None:
    """D-563: rk run -C refuses a worktree whose branch does not start with t/ (the
    lead's dev worktree) and a detached one; without -C such a folder gets a
    temp-only run (D-573); one on t/x runs with or without -C."""
    main, wt, out = worktree()
    tmp: Path = out.parent / "tmp"
    tmp.mkdir()
    ok: Path = add_worktree(main, wt.parent / "ok", ["-b", "t/x"])
    assert sb.task_worktree(str(ok)) == ok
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


def test_task_worktree_found_from_a_subfolder() -> None:
    main, wt, out = worktree()
    (wt / "a" / "b").mkdir(parents=True)
    assert sb.task_worktree(str(wt / "a" / "b")) == wt
    assert sb.task_worktree(str(wt)) == wt


def test_task_worktree_rejects_fakes() -> None:
    main, wt, out = worktree()
    # a submodule-like pointer (not under .git/worktrees)
    (out / "mod").mkdir()
    (out / "mod" / ".git").write_text(f"gitdir: {main / '.git'}\n")
    # a pointer whose back link names another folder
    (out / "other").mkdir()
    real: Path = main / ".git" / "worktrees" / "wt"
    (out / "other" / ".git").write_text(f"gitdir: {real}\n")
    # a .git link to the real pointer
    (out / "link").mkdir()
    os.symlink(wt / ".git", out / "link" / ".git")
    for d in ("mod", "other", "link"):
        try:
            sb.task_worktree(str(out / d))
        except sb.Refused:
            continue
        raise AssertionError(f"{d} taken for a worktree")


def test_task_worktree_that_holds_the_main_repo() -> None:
    base: Path = Path(os.path.realpath(tempfile.mkdtemp(prefix="rkrun-")))
    gd: Path = base / "inner" / ".git" / "worktrees" / "x"
    gd.mkdir(parents=True)
    (gd / "gitdir").write_text(f"{base / '.git'}\n")
    (base / ".git").write_text(f"gitdir: {gd}\n")
    try:
        sb.task_worktree(str(base))
    except sb.Refused as e:
        assert "main repository" in str(e), e
    else:
        raise AssertionError("a worktree that holds its main repo was taken")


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


def test_temp_folders_are_writable() -> None:
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    code: str = (
        "import os, tempfile; p = os.path.join(tempfile.gettempdir(), 'f');"
        "open(p, 'w').write('x'); open('/tmp/rk-run-test-' + str(os.getpid()), 'w')"
        ".write('x'); os.remove('/tmp/rk-run-test-' + str(os.getpid()))"
    )
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], wt)
    assert p.returncode == 0, p.stderr


def test_git_commit_is_denied() -> None:
    """A linked worktree's git folder lies in the main repo: no commit inside."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    (wt / "a.txt").write_text("a")
    assert sb.run(["git", "add", "a.txt"], wt, [], str(wt)) != 0
    assert git(["status", "--porcelain"], wt).stdout.startswith("??")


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


def test_a_run_knows_what_was_told_outside() -> None:  # T-722
    """A run has an empty cache folder, but what rk told this computer's user of a
    changed number is not told again in it; and a run that comes first does not count
    as telling the user."""
    if not SANDBOXED:
        return
    model: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.model"
    )
    say: str = 'two entries were T-1: "B" (added later) is now T-2'

    def line(ev: str, days: int, **f: object) -> dict[str, object]:
        """A line on T-1 from `days` days ago."""
        at: datetime = datetime.now().astimezone() - timedelta(days=days)
        return {"ts": at.isoformat(), "who": "lead", "ev": ev, "id": "T-1", "f": f}

    a, b = (
        line("add", days, type="task", title=title, status="open", owner="lead",
             stage="", note="", links=[], refs=[])
        for days, title in ((4, "A"), (3, "B"))
    )
    moved: dict[str, object] = line("renumber", 2, to="T-2", lines=[model.line_key(b)])
    old: str | None = os.environ.get("XDG_CACHE_HOME")
    try:
        for first in ("outside", "run"):
            main, wt, out = worktree()
            tmp: Path = out.parent / "tmp"
            tmp.mkdir()
            (main / "pm").mkdir()
            (main / "pm/ledger.jsonl").write_text(
                "".join(json.dumps(x) + "\n" for x in (a, b, moved))
            )
            os.environ["XDG_CACHE_HOME"] = str(out)
            outside: list[str] = [PY, "-I", str(RK), "list"]
            inside: list[str] = [
                "--", "/bin/sh", "-c", f"'{PY}' -I '{RK}' list >list.txt 2>said.txt"
            ]
            said: list[int] = []  # how often each command tells it
            for where in (*(["run"] if first == "run" else []),
                          "outside", "run", "run", "outside"):
                if where == "run":  # it cannot write the user's cache
                    rc, err = main_in(wt, inside, [tmp])
                    assert rc == 0, err
                    assert "T-2" in (wt / "list.txt").read_text(), first
                    said.append((wt / "said.txt").read_text().count(say))
                else:
                    p: subprocess.CompletedProcess[str] = subprocess.run(
                        outside, cwd=wt, text=True, capture_output=True
                    )
                    assert p.returncode == 0 and "T-2" in p.stdout, p
                    said.append(p.stderr.count(say))
            assert said[-4:] == [1, 0, 0, 0], (first, said)
    finally:
        if old is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = old


def test_uv_run_with_a_cache_the_run_cannot_write() -> None:
    """DB-283: a UV_CACHE_DIR the caller exported (outside the write area) stopped
    `uv run` ("Could not acquire lock"); a synced project runs in a task worktree
    and temp-only. No network: the project has no packages to install."""
    uv: str | None = shutil.which("uv")
    if not SANDBOXED or uv is None:
        print("SKIP test_uv_run_with_a_cache_the_run_cannot_write: needs uv and an "
              "OS sandbox")
        return
    main, wt, out = worktree()
    tmp: Path = out.parent / "tmp"
    tmp.mkdir()
    (wt / "pyproject.toml").write_text(
        '[project]\nname = "p"\nversion = "0"\nrequires-python = ">=3.9"\n'
    )
    old: str | None = os.environ.get("UV_CACHE_DIR")
    try:
        os.environ["UV_CACHE_DIR"] = str(out.parent / "sync-cache")
        subprocess.run([uv, "sync", "-q", "--offline", "--python", PY], cwd=wt,
                       check=True)
        os.environ["UV_CACHE_DIR"] = str(out)
        for top in (wt, None):
            rc: int = sb.run([uv, "run", "python", "-c", "pass"], top, [tmp], str(wt))
            assert rc == 0, (top, rc)
    finally:
        if old is None:
            os.environ.pop("UV_CACHE_DIR", None)
        else:
            os.environ["UV_CACHE_DIR"] = old
    assert not list(out.iterdir()), "uv wrote to the caller's cache"


def test_temp_only_run_moves_the_project_caches() -> None:
    """DB-286: ruff and mypy fail when they cannot write their cache next to the
    code, so a temp-only run points both to the run's temp folder; in a task
    worktree they keep the project's own (warm) cache."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    code: str = (
        "import os; print(*(os.environ.get(n, '-') for n in "
        "('RUFF_CACHE_DIR', 'MYPY_CACHE_DIR')))"
    )
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], out)
    dirs: list[str] = p.stdout.split()
    assert len(dirs) == 2 and all("/rk-run-" in d for d in dirs), p
    # in a task worktree neither is set, also when the caller exported one: a folder
    # outside the write area stops ruff
    names: tuple[str, ...] = ("RUFF_CACHE_DIR", "MYPY_CACHE_DIR")
    old: dict[str, str | None] = {n: os.environ.get(n) for n in names}
    try:
        for value in (None, str(out)):
            for n in names:
                if value is None:
                    os.environ.pop(n, None)
                else:
                    os.environ[n] = value
            p = rk_run(["--", PY, "-c", code], wt)
            assert p.returncode == 0 and p.stdout.split() == ["-", "-"], (value, p)
    finally:
        for n, v in old.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v


def test_who_is_taken_and_not_passed_on() -> None:
    """DB-287: teammates add --who <name> to every rk command: rk run takes it
    before the `--`, on either side of -C, and the command sees nothing of it; a
    --who after the `--` is the command's own."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    show: list[str] = [PY, "-c", "import os, sys; print(os.getcwd(), sys.argv[1:])"]
    for args in (["--who", "sr1", "-C", str(wt)], ["-C", str(wt), "--who", "sr1"],
                 ["--who=sr1", "-C", str(wt)]):
        p: subprocess.CompletedProcess[str] = rk_run([*args, "--", *show, "a"], out)
        assert p.returncode == 0 and p.stdout.strip() == f"{wt} ['a']", (args, p)
    p = rk_run(["--who", "sr1", "--", *show, "--who", "x"], wt)
    assert p.returncode == 0 and p.stdout.strip() == f"{wt} ['--who', 'x']", p
    for bad in (["--who"], ["--who", "sr1"], ["--who", "--", "true"],
                ["--who", "sr1", "true"], ["-C", "a", "-C", "b", "--", "true"]):
        assert sb.main(bad) == 2, bad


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


def test_nested_run() -> None:
    """rk run inside rk run: Landlock stacks, so the inner run works on Linux; on
    macOS the inner profile names its own run folder, so it differs and the inner
    run refuses (X1, fail closed)."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    inner: list[str] = [PY, "-I", str(RK), "run", "--"]
    p: subprocess.CompletedProcess[str] = rk_run(
        ["--", *inner, *write(wt / "x.txt")], wt
    )
    if sys.platform == "darwin":
        assert p.returncode == sb.REFUSED and not (wt / "x.txt").exists(), p
    else:
        assert p.returncode == 0 and (wt / "x.txt").exists(), p


def test_refuses_below_landlock_abi_4() -> None:
    """D-552: below ABI 4 TCP cannot be denied (below 3 not even truncate, crit1
    B2): refuse (and below 1)."""
    main, wt, out = worktree()
    real_platform: str = sys.platform
    real_abi: Callable[[], int] = sb.landlock_abi
    try:
        sys.platform = "linux"
        for abi, says in ((3, "ABI 3 cannot deny the network"),
                          (2, "ABI 2 cannot deny the network"),
                          (0, "not available")):
            sb.landlock_abi = lambda abi=abi: abi
            try:
                sb.run(write(wt / "t.txt"), wt, [], str(wt))
            except sb.Refused as e:
                assert says in str(e), e
            else:
                raise AssertionError(f"ABI {abi} not refused")
    finally:
        sys.platform = real_platform
        sb.landlock_abi = real_abi
    assert not (wt / "t.txt").exists()


def test_setup_failure_is_one_refusal_line() -> None:
    """crit1 M5: a failing setup (here mkdtemp in a missing folder) is Refused."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    try:
        sb.run(write(wt / "m.txt"), wt, [out / "missing"], str(wt))
    except sb.Refused as e:
        assert "cannot prepare the run" in str(e), e
    else:
        raise AssertionError("a failed mkdtemp was not refused")


def _listener() -> tuple[socket.socket, str]:
    """A Unix socket listening outside any sandbox, in its own folder under /tmp:
    a deep TMPDIR (the release gate's) would pass macOS's 104-byte socket path cap."""
    d: str = os.path.realpath(tempfile.mkdtemp(prefix="rkrun-s-", dir="/tmp"))
    path: str = os.path.join(d, "s.sock")
    srv: socket.socket = socket.socket(socket.AF_UNIX)
    srv.bind(path)
    srv.listen(1)
    srv.settimeout(0.5)
    return srv, path


def test_unix_socket_outside_is_denied() -> None:
    """D-548 (crit1 B1): no Unix socket to a program outside the sandbox; on macOS
    a socket in the run's own temp folder still works, on Linux none does."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    srv, path = _listener()
    code: str = (
        "import socket, sys; s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])"
    )
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code, path], wt)
    assert p.returncode != 0 and "PermissionError" in p.stderr, p
    try:
        srv.accept()
        raise AssertionError("the sandboxed child reached the listener")
    except socket.timeout:
        pass
    finally:
        srv.close()
        os.unlink(path)  # _listener's folder, the only one outside TMP
        os.rmdir(os.path.dirname(path))
    own: str = (
        "import os, socket, tempfile; p = os.path.join(tempfile.gettempdir(), 'o');"
        "a = socket.socket(socket.AF_UNIX); a.bind(p); a.listen(1);"
        "socket.socket(socket.AF_UNIX).connect(p)"
    )
    p = rk_run(["--", PY, "-c", own], wt)
    assert (p.returncode == 0) == (sys.platform == "darwin"), p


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


def test_linux_netlink_route_only() -> None:
    """crit1 R3-3: of the netlink sockets only NETLINK_ROUTE (interface lookups) is
    made; NETLINK_USERSOCK would reach user-space listeners."""
    if sys.platform != "linux":
        return
    main, wt, out = worktree()
    code: str = (
        "import socket, sys; socket.socket(16, socket.SOCK_RAW, int(sys.argv[1]))"
    )
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code, "0"], wt)
    assert p.returncode == 0, p
    p = rk_run(["--", PY, "-c", code, "2"], wt)
    assert p.returncode != 0 and "PermissionError" in p.stderr, p


def test_lookups_and_git_still_work() -> None:
    """Name and user lookups and git work under the network, socket and Mach rules;
    on macOS 'localhost.' asks mDNSResponder (D-552 keeps DNS; no internet needed)."""
    if not SANDBOXED:
        return
    main, wt, out = worktree()
    code: str = (
        "import pwd, socket; socket.getaddrinfo('localhost', 80); pwd.getpwuid(0)"
    )
    if sys.platform == "darwin":
        code += "; socket.getaddrinfo('localhost.', 80)"
    p: subprocess.CompletedProcess[str] = rk_run(["--", PY, "-c", code], wt)
    assert p.returncode == 0, p
    p = rk_run(["--", "git", "status", "--short"], wt)
    assert p.returncode == 0, p
    p = rk_run(["--", "/bin/sh", "-c", "echo e > /dev/stderr"], wt)  # crit1 M4
    assert p.returncode == 0 and p.stderr.strip() == "e", p


def test_no_launchd_job_on_macos() -> None:
    """D-548: launchd would run a job outside the sandbox (job-creation denied). In a
    profile that lets launchctl start, else its own ban would answer (T-721)."""
    if sys.platform != "darwin" or not SANDBOXED:
        return
    main, wt, out = worktree()
    label: str = f"rk.run.test.{os.getpid()}"

    def launchctl(*args: str) -> subprocess.CompletedProcess[str]:
        """`launchctl args` in that profile."""
        argv: list[str] = sb.mac_argv(wt, [], wt, ["launchctl", *args])
        argv[2] = argv[2].replace("(deny process-exec*", "(allow process-exec*")
        return subprocess.run(argv, capture_output=True, text=True, cwd=wt)

    assert launchctl("version").returncode == 0
    try:
        p: subprocess.CompletedProcess[str] = launchctl(
            "submit", "-l", label, "--", "/usr/bin/true"
        )
        assert p.returncode != 0, p
    finally:
        subprocess.run(["launchctl", "remove", label], capture_output=True)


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


def test_refuses_inside_another_macos_sandbox() -> None:
    """X1: macOS cannot apply a different sandbox inside a sandbox: rk run
    refuses before running anything (sandbox_apply: Operation not permitted)."""
    if sys.platform != "darwin":
        return
    main, wt, out = worktree()
    temp: str = os.path.realpath(os.confstr(sb.CS_DARWIN_USER_TEMP_DIR) or "/tmp")
    outer: str = (
        '(version 1)(allow default)(deny file-write*)(allow file-write* '
        f'(subpath "{temp}") (subpath "/private/tmp") (literal "/dev/null"))'
    )
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [sb.SANDBOX_EXEC, "-p", outer, PY, "-I", str(RK), "run", "--",
         *write(wt / "y.txt")], cwd=wt, text=True, capture_output=True,
    )
    assert p.returncode == sb.REFUSED, p
    assert "already inside a sandbox" in p.stderr, p.stderr
    assert not (wt / "y.txt").exists()


def test_linux_landlock_abi() -> None:
    if sys.platform != "linux":
        return
    abi: int = sb.landlock_abi()
    assert abi >= 1, "no Landlock on this kernel: rk run refuses here"
    print(f"  Landlock ABI {abi}")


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
        assert team._team_deny(cmd, repo, repo) is False, cmd
    for cmd in refused:
        assert team._team_deny(cmd, repo, repo) is True, cmd


def test_guard_passes_one_rk_run_dash_c_line() -> None:
    """DB-277: rk run -C <one plain or single-quoted path word> -- ... passes as rk
    run -- ... does; a -C word the shell would expand, a VAR= word and cd && rk run
    are refused; the refusal teaches -C."""
    repo: str = os.path.realpath(tempfile.mkdtemp(prefix="rkrun-guard-"))
    passes: list[str] = [
        "rk run -C /nowhere/wt -- python3 scripts/make_plot.py",
        "rk run -C '/nowhere/my wt' -- python3 a.py",
        "rk run -C ../wt -- python3 a.py 2>&1 | tail -5",
        "rk run -C /nowhere/wt -- python3 a.py | grep -v PASS",
        "rk run --who sr1 -C /nowhere/wt -- python3 a.py",  # DB-287
        "rk run -C /nowhere/wt --who sr1 -- sh -c 'cat *.txt'",
    ]
    refused: list[str] = [
        "rk run --who sr1 -C $WT -- python3 a.py",
        "rk run --who $WHO -- python3 a.py",
        "rk run -C $(pwd) -- python3 a.py",
        "rk run -C `pwd` -- python3 a.py",
        "rk run -C $WT -- python3 a.py",
        'rk run -C "$WT" -- python3 a.py',
        "rk run -C ${WT} -- python3 a.py | tail -5",
        "rk run -C /nowhere/wt* -- python3 a.py",
        "rk run -C /nowhere/w? -- python3 a.py",
        "rk run -C ~/wt -- python3 a.py",
        "rk run -C /nowhere/{a,b} -- python3 a.py",
        "WT=/nowhere/wt rk run -C /nowhere/wt -- python3 a.py",
        "rk run -C /nowhere/wt -- python3 a.py; rm -rf b",
        "cd /nowhere/wt && rk run -- python3 a.py",
        "cd /nowhere/wt; rk run -- python3 a.py",
    ]
    for cmd in passes:
        assert team._team_deny(cmd, repo, repo) is False, cmd
    for cmd in refused:
        assert team._team_deny(cmd, repo, repo) is True, cmd
    why: str = team._team_why("rk run -C $WT -- python3 a.py", repo, repo)
    assert "`$WT`" in why, why
    # D-573: the refusal names rk run for any line, reads included, both forms
    # crit5 B1: "your" task worktree, never another agent's; m2: temp-only outside one
    for says in ("reads included", "rk run -- sh -c '<line>' outside a task worktree",
                 "temp folders", "rk run -C <your task worktree> -- sh -c '<line>'"):
        assert says in team.TEAM_DENY, (says, team.TEAM_DENY)


def test_a_temp_folder_macos_does_not_name_is_a_refusal() -> None:
    """DB-318: inside Codex's read-only sandbox os.confstr raises (Errno 5): one
    refusal line, no traceback, and nothing runs."""
    if sys.platform != "darwin":
        return
    main, wt, out = worktree()
    real: Callable[..., str | None] = os.confstr
    err: io.StringIO = io.StringIO()

    def fails(name: int | str) -> str | None:
        raise OSError(5, "Input/output error")

    os.confstr = fails
    try:
        with contextlib.redirect_stderr(err):
            rc: int = sb.main(["-C", str(wt), "--", *write(wt / "no.txt")])
    finally:
        os.confstr = real
    says: list[str] = err.getvalue().splitlines()
    assert rc == sb.REFUSED and len(says) == 1, (rc, says)
    assert says[0].endswith("hand the line to the lead as a plain line."), says
    assert not (wt / "no.txt").exists()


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


def push_commit_install(kind: str, lines: tuple[str, ...]) -> None:
    """Each teammate line of `kind` is refused with the switch on and reaches the
    agent tool's own check (no opinion of the guard) with it off."""
    main, wt, _ = ledger_repo(True)
    for cwd in (main, wt):
        for cmd in lines:
            config(main, "")
            said: str = guard(cwd, "Bash", {"command": cmd})
            assert said.startswith("deny: Hand it to the lead"), (kind, cmd, said)
            config(main, OFF)
            said = guard(cwd, "Bash", {"command": cmd})
            assert said == "", (kind, cmd, said)


def test_switched_off_a_push_goes_to_the_tool() -> None:
    push_commit_install("push", ("git push", "git push --force origin main"))


def test_switched_off_a_commit_goes_to_the_tool() -> None:
    push_commit_install(
        "commit", ("git commit -m 'T-1: x'", "git commit --amend", "git rebase main")
    )


def test_switched_off_an_install_goes_to_the_tool() -> None:
    push_commit_install("install", ("pip install x", "uv sync", "npm install x"))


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
    )
    lead: tuple[str, ...] = (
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


def test_a_broken_git_file_leaves_the_sandbox_on() -> None:
    """crit50 F1: a NUL byte in the worktree's .git file crashed the hook, so nothing
    was refused. The switch in the worktree's own copy has no say then either."""
    main, wt, _ = ledger_repo(True)
    config(wt, OFF)
    (wt / ".git").write_text("gitdir: /x\0y/.git/worktrees/wt\n")
    said: str = guard(wt, "Bash", {"command": "git push"})
    assert said.startswith("deny: Hand it to the lead"), said


def test_the_packed_struct_names_its_layout() -> None:
    """Python 3.15 warns of a `_pack_` without `_layout_`. The kernel's struct is
    packed: 12 bytes, the file descriptor at 8, on every Python."""
    struct: Any = sb._PathBeneath
    assert (ctypes.sizeof(struct), struct.parent_fd.offset) == (12, 8), struct
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [PY, "-I", "-W", "error", str(stand.SCRIPTS / "agents" / "sandbox.py")],
        text=True,
        capture_output=True,
    )
    assert "Warning" not in p.stderr, p.stderr[-300:]
    assert struct._layout_ == "ms"


# the tests that run where rk run has no sandbox (Windows)
ON_ANY_OS: tuple[Callable[[], None], ...] = (
    test_the_packed_struct_names_its_layout,
    test_usage, test_refuses_on_other_os, test_temp_only_run_outside_a_task_worktree,
    test_dash_c_refuses_what_is_no_task_worktree,
    test_guard_passes_one_rk_run_line_only, test_guard_passes_one_rk_run_dash_c_line,
    test_switched_off_rk_run_starts_nothing,
    test_switched_off_a_teammates_line_goes_to_the_tool,
    test_switched_off_a_push_goes_to_the_tool,
    test_switched_off_a_commit_goes_to_the_tool,
    test_switched_off_an_install_goes_to_the_tool,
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
