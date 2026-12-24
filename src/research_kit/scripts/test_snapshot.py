#!/usr/bin/env python3
"""Tests for `rk handoff snapshot` (W3, hook/session.py `snapshot`). Run: python3 -I
test_snapshot.py (PASS/FAIL per test). The `rk hook pre-compact` rows live in
adapters/plugin/hooks/test-handoff-hook.sh and pass unchanged.

Each run gets a clean environment: no RK_HARNESS, no session ids, HOME and the cache
folders in a temp dir; RK_BIN is a wrapper that runs this checkout's rk.py."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

HERE: Path = Path(__file__).resolve().parent
_spec: ModuleSpec | None = importlib.util.spec_from_file_location(
    "test_stand_in", HERE / "test_stand_in.py"
)
assert _spec is not None and _spec.loader is not None
stand: ModuleType = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stand)
RK: Path = HERE / "rk.py"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_snapshot-"))
STAMP: str = r"auto-\d{8}T\d{6}Z"


def wrapper(name: str, body: str, exe: str = "rk") -> Path:
    """An executable stand-in (`rk`, or `exe`) in its own temp folder."""
    p: Path = TMP / name / exe
    p.parent.mkdir(parents=True)
    return stand.stand_in(p, "#!/bin/sh\n" + body)


REAL: Path = wrapper("real", f'exec "{sys.executable}" -I "{RK}" "$@"\n')
# a console script as uv installs one: sys.argv[0] is the script, an executable file
(TMP / "console").mkdir()
CONSOLE: Path = stand.console_script(
    TMP / "console" / "rk",
    "import importlib.util, sys\n"
    f"spec = importlib.util.spec_from_file_location('rk_main', {str(RK)!r})\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
    "sys.exit(mod.main())\n",
)


def run(
    args: list[str], cwd: Path, rk: Path | None = REAL, **extra: str
) -> subprocess.CompletedProcess[str]:
    """`rk <args>` through rk.py; `rk` None: the command is the console script
    CONSOLE and RK_BIN is not set."""
    env: dict[str, str] = stand.bare_env(**{
        "HOME": str(TMP), "XDG_CACHE_HOME": str(TMP / "c"),
        "RK_INDEX_DIR": str(TMP / "i"), **extra,
    })
    if rk is not None:
        env.setdefault("RK_BIN", str(rk))
    cmd: list[str] = (
        [sys.executable, "-I", str(RK), *args] if rk is not None
        else [str(CONSOLE), *args]
    )
    return subprocess.run(
        cmd, cwd=cwd, env=env, check=False, capture_output=True, text=True,
        timeout=120,
    )


def repo(name: str, git: bool = False) -> Path:
    r: Path = TMP / name
    (r / "pm").mkdir(parents=True)
    row: dict[str, object] = {
        "ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add", "id": "T-1",
        "f": {"type": "task", "title": "first job", "status": "open", "owner": "sr1",
              "stage": "", "note": "n", "desc": "d", "links": [], "refs": []},
    }
    (r / "pm" / "ledger.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    if git:
        subprocess.run(["git", "init", "-q", str(r)], check=True)
    return r


def files(r: Path) -> list[Path]:
    return sorted((r / "pm" / "handoffs" / "compact").glob("auto-*.md"))


def test_writes_the_state_file_and_prints_its_path() -> None:
    r: Path = repo("plain")
    p: subprocess.CompletedProcess[str] = run(["handoff", "snapshot"], r)
    assert p.returncode == 0 and p.stderr == "", (p.returncode, p.stderr)
    (f,) = files(r)
    assert Path(p.stdout.strip()).resolve() == f.resolve(), p.stdout  # macOS /var
    assert re.fullmatch(STAMP + r"\.md", f.name), f.name  # no session id: no token
    body: str = f.read_text(encoding="utf-8")
    assert "## rk list\n" in body and "T-1" in body, body
    assert "## rk recent -n 30\n" in body and "add T-1" in body, body
    assert body.index("## rk list") < body.index("## rk recent") < body.index("## git")
    assert "## git status --short\n(no git repository here" in body, body


def test_git_status_goes_in_a_git_repo() -> None:
    r: Path = repo("gitrepo", git=True)
    assert run(["handoff", "snapshot"], r).returncode == 0
    body: str = files(r)[0].read_text(encoding="utf-8")
    assert "## git status --short\n" in body and "?? pm/" in body, body
    assert "no git repository" not in body


def test_token_option_and_session_id() -> None:
    r: Path = repo("tok")
    assert run(["handoff", "snapshot", "--token", "01"], r).returncode == 0
    assert re.fullmatch(STAMP + r"-01\.md", files(r)[0].name), files(r)
    r2: Path = repo("tok2")
    p: subprocess.CompletedProcess[str] = run(
        ["handoff", "snapshot"], r2, RK_SESSION_ID="abcdefgh-test-session"
    )
    assert p.returncode == 0, p.stderr
    assert re.fullmatch(STAMP + r"-abcdefgh\.md", files(r2)[0].name), files(r2)


def test_the_folder_comes_from_claude_project_dir() -> None:
    r: Path = repo("proj")
    p: subprocess.CompletedProcess[str] = run(
        ["handoff", "snapshot"], TMP, CLAUDE_PROJECT_DIR=str(r)
    )
    assert p.returncode == 0 and len(files(r)) == 1, (p.stdout, p.stderr)


def test_no_ledger_writes_nothing() -> None:
    bare: Path = TMP / "bare"
    bare.mkdir()
    p: subprocess.CompletedProcess[str] = run(["handoff", "snapshot"], bare)
    assert p.returncode == 1 and p.stdout == "", (p.returncode, p.stdout)
    assert "no ledger here" in p.stderr, p.stderr
    assert not (bare / "pm").exists()


def test_bad_calls_exit_2() -> None:
    r: Path = repo("bad")
    for args in (["handoff"], ["handoff", "nope"], ["handoff", "snapshot", "x"],
                 ["handoff", "snapshot", "--token"],
                 ["handoff", "snapshot", "--token", "a/b"],
                 # exp3: an option word is no token (it wrote auto-<stamp>---help.md)
                 ["handoff", "snapshot", "--token", "--help"],
                 ["handoff", "snapshot", "--token", ""]):
        p: subprocess.CompletedProcess[str] = run(args, r)
        assert p.returncode == 2 and p.stdout == "", (args, p.returncode, p.stderr)
    assert files(r) == []


def test_help_exits_0_and_writes_nothing() -> None:  # DB-269
    r: Path = repo("help")
    for args in (["handoff", "--help"], ["handoff", "-h"],
                 ["handoff", "snapshot", "--help"], ["handoff", "snapshot", "-h"]):
        p: subprocess.CompletedProcess[str] = run(args, r)
        assert p.returncode == 0 and p.stderr == "", (args, p.returncode, p.stderr)
        assert p.stdout.startswith("usage: rk handoff snapshot [--token TOK]\n"), args
    assert files(r) == []


def test_a_hung_rk_leaves_a_line_each_and_ends_in_time() -> None:
    r: Path = repo("hung")
    slow: Path = wrapper("slow", "exec sleep 30\n")
    p: subprocess.CompletedProcess[str] = run(
        ["handoff", "snapshot"], r, rk=slow, RK_HOOK_TIMEOUT="1"
    )
    assert p.returncode == 0, p.stderr
    note: str = "(rk did not answer in 1 s: nothing from rk here)"
    body: str = files(r)[0].read_text(encoding="utf-8")
    want: str = f"## rk list\n{note}\n## rk recent -n 30\n{note}\n## git status"
    assert want in body, body


def test_a_spent_budget_is_named_not_the_timeout() -> None:  # DB-229
    """A call the run's shared budget skips or cuts names the budget, not the
    per-call RK_HOOK_TIMEOUT (in process: only `rk hook` sets the budget's start)."""
    import importlib.util
    import os
    import time
    from importlib.machinery import ModuleSpec
    from types import ModuleType

    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "hook_t", HERE / "hook" / "main.py"
    )
    assert spec is not None and spec.loader is not None
    hook: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["hook_t"] = hook
    spec.loader.exec_module(hook)  # it makes the package research_kit known
    base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
    hook_session: ModuleType = importlib.import_module(
        "research_kit.scripts.hook.session"
    )
    r: Path = repo("spent")
    slow: Path = wrapper("slow-spent", "exec sleep 30\n")
    note: str = (
        f"(this hook run's {base.HOOK_BUDGET:g} s budget ran out before rk answered: "
        "nothing from rk here)\n"
    )
    old: str | None = os.environ.get("RK_BIN")
    limits: list[float] = []  # of each program the hook starts

    def hung(*_args: Any, timeout: float, **_kwargs: Any) -> None:
        limits.append(timeout)
        raise subprocess.TimeoutExpired("rk", timeout)

    try:
        os.environ["RK_BIN"] = str(slow)
        # skipped: nothing is left; cut: 9 s are left, under the 10 s per call
        for left, started in ((-1, 0), (9, 1)):
            base._START[:] = [time.monotonic() - base.HOOK_BUDGET + left]
            base._HUNG[0] = base._SPENT[0] = False
            limits.clear()
            with mock.patch.object(subprocess, "run", hung):
                got: str = hook_session._rk_part(["list"], str(r))
            assert got == note, (left, got)
            assert len(limits) == started and all(x <= left for x in limits), limits
        base._START[:] = []  # no budget: the per-call timeout ran out
        base._HUNG[0] = base._SPENT[0] = False
        os.environ["RK_HOOK_TIMEOUT"] = "1"
        got = hook_session._rk_part(["list"], str(r))
        assert got == "(rk did not answer in 1 s: nothing from rk here)\n", got
    finally:
        base._START[:] = []
        base._HUNG[0] = base._SPENT[0] = False
        os.environ.pop("RK_HOOK_TIMEOUT", None)
        if old is None:
            os.environ.pop("RK_BIN", None)
        else:
            os.environ["RK_BIN"] = old


def test_no_inner_rk_leaves_a_line_each() -> None:  # crit14 m2
    r: Path = repo("norkbin")
    assert run(["handoff", "snapshot"], r, RK_BIN="/nonexistent/rk").returncode == 0
    note: str = "(rk not found: nothing from rk here)"
    body: str = files(r)[0].read_text(encoding="utf-8")
    want: str = f"## rk list\n{note}\n## rk recent -n 30\n{note}\n## git status"
    assert want in body, body


def test_an_rk_that_cannot_start_leaves_a_plain_note() -> None:  # DB-233
    r: Path = repo("norkexec")
    bad: Path = TMP / "badexec" / "rk"
    bad.parent.mkdir()
    bad.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
    bad.chmod(0o755)
    assert run(["handoff", "snapshot"], r, rk=bad).returncode == 0
    note: str = "(rk could not be started: nothing from rk here)"
    body: str = files(r)[0].read_text(encoding="utf-8")
    want: str = f"## rk list\n{note}\n## rk recent -n 30\n{note}\n## git status"
    assert want in body, body
    assert "No such file" not in body, body


def test_the_running_rk_is_the_inner_rk_when_rk_bin_is_unset() -> None:  # m2
    r: Path = repo("console")
    p: subprocess.CompletedProcess[str] = run(["handoff", "snapshot"], r, rk=None)
    assert p.returncode == 0, p.stderr
    body: str = files(r)[0].read_text(encoding="utf-8")
    assert "rk not found" not in body and "T-1" in body, body


def test_git_notes_name_their_cause() -> None:  # crit14 m3
    nogit: Path = TMP / "emptypath"
    nogit.mkdir()
    r: Path = repo("git127", git=True)
    assert run(["handoff", "snapshot"], r, PATH=str(nogit)).returncode == 0
    body: str = files(r)[0].read_text(encoding="utf-8")
    assert "## git status --short\n(git not found: nothing from git here)\n" in body
    assert "no git repository" not in body, body
    failing: Path = wrapper("gitfail", "exit 3\n", "git")
    r2: Path = repo("git3", git=True)
    assert run(["handoff", "snapshot"], r2, PATH=str(failing.parent)).returncode == 0
    body = files(r2)[0].read_text(encoding="utf-8")
    assert "(git status failed, exit 3: nothing from git here)" in body, body


def main() -> int:
    tests: list[tuple[str, Callable[[], None]]] = [
        (n, f) for n, f in globals().items() if n.startswith("test_") and callable(f)
    ]
    failed: list[str] = []
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except KeyboardInterrupt:
            raise
        except BaseException as e:  # SystemExit from argparse too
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
        else:
            # Windows does not delete git's read-only object files
            shutil.rmtree(TMP, ignore_errors=stand.WINDOWS)
    sys.exit(rc)
