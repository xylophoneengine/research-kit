#!/usr/bin/env python3
"""Tests for harness.py (rk caps, the verb line) and the capability files in adapters/.
Run: python3 -I test_caps.py (PASS/FAIL per test).

Every process that runs rk gets a clean environment: no RK_HARNESS, no
CLAUDE_CODE_SESSION_ID, no RK_SESSION_ID, HOME and the cache folders in a temp dir."""

from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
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

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

RK: Path = stand.SCRIPTS / "rk.py"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_caps-"))
def load(name: str, file: str) -> ModuleType:
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


load("rk", "rk.py")  # makes the package research_kit known
caps: ModuleType = load("caps_t", "harness.py")
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")


def env(**extra: str) -> dict[str, str]:
    """The environment of a run: temp HOME and caches, none of the session signals."""
    return stand.bare_env(**{
        "HOME": str(TMP), "XDG_CACHE_HOME": str(TMP / "c"),
        "RK_INDEX_DIR": str(TMP / "i"), **extra,
    })


def rk(args: list[str], cwd: Path, **extra: str) -> tuple[int, str, str]:
    p: subprocess.CompletedProcess[str] = subprocess.run(
        [sys.executable, "-I", str(RK), *args], cwd=cwd, env=env(**extra),
        capture_output=True, text=True, timeout=60, check=False,
    )
    return p.returncode, p.stdout, p.stderr


def ledger_repo(name: str) -> Path:
    """A temp repo with one open task, found by rk from its folder."""
    repo: Path = TMP / name
    (repo / "pm").mkdir(parents=True)
    row: dict[str, object] = {
        "ts": "2026-01-05T09:00:00+00:00", "who": "lead", "ev": "add", "id": "T-1",
        "f": {"type": "task", "title": "first job", "status": "open", "owner": "sr1",
              "stage": "", "note": "n", "desc": "d", "links": [], "refs": []},
    }
    ledger_lines.put(repo, [json.dumps(row)], "0123456789abcdef")
    return repo


# ---- R1: the files ---------------------------------------------------------------


# ---- R2: detection, one test per branch, each alone --------------------------------


def test_detect_vibe_branches() -> None:
    vb: dict[str, str] = {"VIBE_SESSION": "1"}
    assert caps.detect(vb) == "vibe"
    assert caps.detect({**vb, "CLAUDE_CODE_SESSION_ID": "s"}) == "vibe"
    assert caps.detect(
        {**vb, "OPENCODE_SESSION_ID": "o", "CODEX_THREAD_ID": "t"}
    ) == "vibe"
    assert caps.detect({**vb, "RK_HARNESS": "codex"}) == "codex"
    assert caps.detect({**vb, "RK_HARNESS": "no-such-tool"}) == "none"
    assert caps.detect_env({**vb, "RK_HARNESS": "none"}) == "vibe"
    assert caps.detect_env({"VIBE_SESSION": ""}) == "none"
    assert caps.load("vibe")["detect"]["env"] == "VIBE_SESSION"
    load("rk_hook_for_vibe_detect", "hook/main.py")  # it makes the package known
    base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
    assert base.HOOK_DETECT == caps.DETECT, (base.HOOK_DETECT, caps.DETECT)


# ---- R3: rk caps ------------------------------------------------------------------


def test_caps_claude_code_enforces_through_pre_tool() -> None:
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="claude-code")
    guards: list[str] = [ln for ln in out.splitlines() if ln.startswith("guard ")]
    assert rc == 0 and len(guards) == 5, out
    assert all(": enforced (pre-tool): " in ln for ln in guards), guards
    assert "verb ASK: the AskUserQuestion tool" in out


# ---- R9: the verb line --------------------------------------------------------------


def test_session_start_leads_with_the_verb_line_in_both_modes() -> None:
    repo: Path = ledger_repo("r9")
    for mode in ("start", "post"):
        rc, out, _ = rk(["session-start", "--mode", mode], repo, RK_HARNESS="none")
        first: str = out.splitlines()[0]
        assert rc == 0 and first == caps.verb_line("none"), (mode, out)
        assert "T-1" in out
    rc, out, _ = rk(["session-start"], repo, CLAUDE_CODE_SESSION_ID="abc")
    assert out.startswith("verbs (claude-code): "), out


def test_session_start_names_the_rule_files_a_worktree_lacks() -> None:
    """In a linked worktree of a local-only repo (pm/ and AGENTS.md are not in git
    there) one line gives the main checkout's rule files; nowhere else."""
    main: Path = ledger_repo("d1").resolve()
    (main / "AGENTS.md").write_text("## Project appendix\nMode: full\n")
    (main / "pm" / "kinds").mkdir(exist_ok=True)
    for kind in ("software", "paper"):
        (main / "pm" / "kinds" / f"{kind}.md").write_text(f"# Kind: {kind}\n")
    (main / ".git").mkdir()
    wt: Path = TMP / "d1-wt"
    (wt / "sub").mkdir(parents=True)
    (wt / ".git").write_text(f"gitdir: {main}/.git/worktrees/d1-wt\n")
    kinds: Path = main / "pm" / "kinds"
    want: str = (
        f"rules (not in this worktree, read them there): {main / 'AGENTS.md'}, "
        f"{kinds / 'paper.md'}, {kinds / 'software.md'}"
    )

    def said(cwd: Path, *argv: str) -> list[str]:
        rc, out, _ = rk(["session-start", *argv], cwd, RK_HARNESS="none")
        assert rc == 0 and "T-1" in out, out
        return [x for x in out.splitlines() if x.startswith("rules (")]

    assert said(wt) == [], "a tracked repo has its rules in every worktree"
    (main / "pm" / "config.json").write_text('{"pm": "local"}')
    assert said(wt) == said(wt / "sub") == said(wt, "--mode", "post") == [want]
    assert said(main) == []
    rc, out, _ = rk(["session-start", "--budget", "500"], wt, RK_HARNESS="none")
    assert rc == 0 and len(out) <= 500, len(out)
    # a helper after its compact gets that line too, and nothing of the lead's
    helper: list[str] = ["session-start", "--mode", "helper"]
    assert rk(helper, wt, RK_HARNESS="none")[:2] == (0, want + "\n")
    assert rk([*helper, "--budget", "40"], wt, RK_HARNESS="none")[:2] == (0, "")
    # only what the worktree lacks is named
    (wt / "AGENTS.md").write_text("its own\n")
    assert said(wt / "sub") == [want.replace(f"{main / 'AGENTS.md'}, ", "")]
    (wt / "pm" / "kinds").mkdir(parents=True)
    for kind in ("software", "paper"):
        (wt / "pm" / "kinds" / f"{kind}.md").write_text(f"# Kind: {kind}\n")
    assert said(wt) == []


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
