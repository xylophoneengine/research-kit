#!/usr/bin/env python3
"""Tests for `rk handoff snapshot` (W3, hook/handoff_files.py). Run: python3 -I
test_snapshot.py (PASS/FAIL per test). The `rk hook pre-compact` rows live in
hooks/test-handoff-hook.sh and pass unchanged.

Each run gets a clean environment: no RK_HARNESS, no session ids, HOME and the cache
folders in a temp dir; RK_BIN is a wrapper that runs this checkout's rk.py."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files

RK: Path = stand.SCRIPTS / "rk.py"
PATIENT: Path = Path(__file__).resolve().parent / "hooks" / "test-patient.py"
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
        [sys.executable, "-I", *([str(PATIENT)] if "RK_LIMIT" in extra else []),
         str(RK), *args] if rk is not None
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
    ledger_lines.write(r, ledger_lines.in_weeks([json.dumps(row)]), PROJECT)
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
    # no RK_BIN and no rk on PATH: a console script by its path, then python3 rk.py
    for name, rk, env in (("bypath", None, {}), ("byfile", REAL, {"RK_BIN": ""})):
        r2: Path = repo(name)
        assert run(["handoff", "snapshot"], r2, rk=rk, **env).returncode == 0
        assert "add T-1" in files(r2)[0].read_text(encoding="utf-8"), name


def test_a_part_that_fails_or_hangs_costs_only_itself() -> None:
    r: Path = repo("parts")
    spec: ModuleSpec | None = importlib.util.spec_from_file_location("rk_parts", RK)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(importlib.util.module_from_spec(spec))
    base: Any = importlib.import_module("research_kit.scripts.hook.base")
    made: Any = importlib.import_module("research_kit.scripts.hook.handoff_files")
    hang: bool = hasattr(signal, "SIGALRM")  # Windows: only the hook's limit

    def rk_here(argv: list[str], merge: bool) -> tuple[int, str]:
        if argv[0] == "list":
            raise KeyError("a fault of rk")
        if hang:
            time.sleep(60)
        return 0, "recent\n"

    env: dict[str, str] = {"PATH": os.environ["PATH"], "CLAUDE_PROJECT_DIR": str(r)}
    with mock.patch.dict(os.environ, env, clear=True), \
            mock.patch.object(base, "RK_TIMEOUT", 5.0), \
            contextlib.redirect_stdout(io.StringIO()):
        assert made.snapshot_main(["snapshot"], rk_here) == 0
    body: str = files(r)[0].read_text(encoding="utf-8")
    second: str = (
        "(rk did not answer in time: nothing from rk here)\n" if hang else "recent\n"
    )
    assert (
        "## rk list\n(rk failed: nothing from rk here)\n"
        f"## rk recent -n 30\n{second}## git status --short\n"
        "(no git repository here"
    ) in body, body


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
