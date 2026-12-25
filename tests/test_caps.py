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
import test_stand_in as stand  # noqa: E402

RK: Path = stand.SCRIPTS / "rk.py"
TMP: Path = Path(tempfile.mkdtemp(prefix="test_caps-"))
VERB_LINE_RE: re.Pattern[str] = re.compile(
    r"verbs \([a-z0-9-]+\): ASK=\S+ SPAWN=\S+ MESSAGE=\S+ ROSTER=\S+ DONE=\S+ WAIT=\S+"
    r"; forms: rk caps"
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
    (repo / "pm" / "ledger.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    return repo


# ---- R1: the files ---------------------------------------------------------------


def test_known_has_five() -> None:
    assert caps.known() == [
        "claude-code", "codex", "none", "opencode", "vibe"
    ], caps.known()


def test_detect_order_is_explicit_and_matches_the_files() -> None:
    assert [h for h, _ in caps.DETECT] == ["vibe", "opencode", "codex", "claude-code"]
    for h, var in caps.DETECT:
        assert caps.load(h)["detect"]["env"] == var, h


def test_every_file_passes_the_schema() -> None:
    for p in sorted((stand.PKG / "adapters").glob("*.json")):
        data: object = json.loads(p.read_text(encoding="utf-8"))
        assert caps.check(data, p.stem) == [], (p.name, caps.check(data, p.stem))
        assert caps.load(p.stem)["harness"] == p.stem


def test_schema_refuses_each_break() -> None:
    good: dict[str, Any] = caps.load("claude-code")
    cases: list[Callable[[dict[str, Any]], object]] = [
        lambda d: d.pop("guards"),
        lambda d: d.update(extra=1),
        lambda d: d.update(harness="other"),
        lambda d: d.update(detect={"env": 5}),
        lambda d: d["verbs"].pop("WAIT"),
        lambda d: d["verbs"].update(NEW={"short": "x", "form": "y"}),
        lambda d: d["verbs"]["ASK"].update(short="has space"),
        lambda d: d["verbs"]["ASK"].update(short="x" * 25),
        lambda d: d["verbs"]["ASK"].update(form="x" * 161),
        lambda d: d["verbs"]["ASK"].update(form="two\nlines"),
        lambda d: d["verbs"]["ASK"].update(extra="x"),
        lambda d: d["guards"].pop("brief"),
        lambda d: d["guards"]["brief"].update(event="start"),
        lambda d: d["guards"]["brief"].update(rule="x" * 201),
        lambda d: d["guards"]["brief"].update(rule=""),
    ]
    for i, mutate in enumerate(cases):
        bad: dict[str, Any] = copy.deepcopy(good)
        mutate(bad)
        assert caps.check(bad, "claude-code"), f"case {i} passed"
    assert caps.check([], "x") and caps.check("s", "x")


def test_load_refuses_unknown() -> None:
    try:
        caps.load("nope")
    except ValueError:
        return
    raise AssertionError("load('nope') did not raise")


def test_guard_events_are_events_the_hook_accepts() -> None:  # R4
    hook: ModuleType = load("rk_hook_for_caps", "hook/main.py")
    for name in caps.known():
        for g, ent in caps.load(name)["guards"].items():
            if ent["event"] is not None:
                assert ent["event"] in hook.EVENTS, (name, g, ent["event"])
    assert set(caps.GUARD_EVENTS) <= set(hook.EVENTS)


IMPERATIVES: tuple[str, ...] = (
    "write", "check", "do", "run", "use", "send", "start", "end", "wait", "poll",
    "ask", "read", "keep", "put", "make", "call", "list", "stay", "go", "no",
    "spawn", "tell", "reply", "print", "type",
)


def test_forms_are_phrases_that_read_after_via() -> None:  # I1; crit14 B2
    """`{{ASK}}` renders as `via <form>`: a form is a noun phrase, not a clause that
    opens with a verb. A word list, not a parser: it catches the usual slip."""
    for name in caps.known():
        for v, ent in caps.load(name)["verbs"].items():
            first: str = ent["form"].split()[0].lower().rstrip(",:;")
            assert first not in IMPERATIVES, (name, v, ent["form"])
            assert not ent["form"].endswith("."), (name, v, ent["form"])


def test_detect_env_of_each_file_is_what_detect_reads() -> None:  # crit14 m4
    """detect() names the signal itself; the file's detect.env must be that signal,
    so the two cannot drift (a file naming another variable fails here)."""
    for name in caps.known():
        var: str | None = caps.load(name)["detect"]["env"]
        if var is None:
            assert caps.detect({}) == "none" and name == "none", name
        else:
            assert caps.detect({var: "x"}) == name, (name, var)
            assert caps.detect({}) != name, name


def test_none_has_no_enforced_guard() -> None:
    for g, ent in caps.load("none")["guards"].items():
        assert ent["event"] is None, g


# ---- R2: detection, one test per branch, each alone --------------------------------


def test_detect_rk_harness_known() -> None:
    assert caps.detect({"RK_HARNESS": "claude-code"}) == "claude-code"
    assert caps.detect({"RK_HARNESS": "none"}) == "none"


def test_detect_rk_harness_unknown_is_none() -> None:
    assert caps.detect({"RK_HARNESS": "no-such-tool"}) == "none"
    assert caps.detect(
        {"RK_HARNESS": "no-such-tool", "CLAUDE_CODE_SESSION_ID": "s"}
    ) == "none"


def test_detect_rk_harness_wins_over_session_id() -> None:
    assert caps.detect({"RK_HARNESS": "none", "CLAUDE_CODE_SESSION_ID": "s"}) == "none"


def test_detect_session_id() -> None:
    assert caps.detect({"CLAUDE_CODE_SESSION_ID": "abc"}) == "claude-code"
    assert caps.detect({"RK_HARNESS": "", "CLAUDE_CODE_SESSION_ID": "abc"}) == (
        "claude-code"
    )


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


def test_vibe_spawn_form_says_instructions_are_required() -> None:
    form: str = caps.load("vibe")["verbs"]["SPAWN"]["form"]
    assert "instructions" in form and "config_name" in form, form


def test_detect_opencode_branches() -> None:
    oc: dict[str, str] = {"OPENCODE_SESSION_ID": "ses_x"}
    assert caps.detect(oc) == "opencode"
    assert caps.detect(
        {**oc, "CODEX_THREAD_ID": "t", "CLAUDE_CODE_SESSION_ID": "s"}
    ) == "opencode"
    assert caps.detect({**oc, "RK_HARNESS": "codex"}) == "codex"
    assert caps.detect({**oc, "RK_HARNESS": "no-such-tool"}) == "none"
    assert caps.detect_env({**oc, "RK_HARNESS": "none"}) == "opencode"
    assert caps.detect_env({"OPENCODE_SESSION_ID": ""}) == "none"


def test_detect_codex_branches() -> None:
    assert caps.detect({"CODEX_THREAD_ID": "t"}) == "codex"
    assert caps.detect(
        {"CODEX_THREAD_ID": "t", "CLAUDE_CODE_SESSION_ID": "s"}
    ) == "codex"
    assert caps.detect({"CLAUDE_CODE_SESSION_ID": "s"}) == "claude-code"
    assert caps.detect(
        {"RK_HARNESS": "claude-code", "CODEX_THREAD_ID": "t"}
    ) == "claude-code"
    assert caps.detect(
        {"RK_HARNESS": "no-such-tool", "CODEX_THREAD_ID": "t"}
    ) == "none"
    assert caps.detect_env({"RK_HARNESS": "none", "CODEX_THREAD_ID": "t"}) == "codex"
    assert caps.detect_env({"CODEX_THREAD_ID": ""}) == "none"


def test_detect_nothing_is_none() -> None:
    assert caps.detect({}) == "none"
    assert caps.detect({"RK_HARNESS": "", "CLAUDE_CODE_SESSION_ID": ""}) == "none"


def test_detect_reads_the_process_env_by_default() -> None:
    rc, out, _ = rk(["caps"], TMP, CLAUDE_CODE_SESSION_ID="abc")
    assert rc == 0 and out.startswith("harness: claude-code\n"), out


# ---- R3: rk caps ------------------------------------------------------------------


def test_caps_none_is_all_advisory() -> None:
    rc, out, err = rk(["caps"], TMP, RK_HARNESS="none")
    lines: list[str] = out.splitlines()
    assert rc == 0 and err == "", (rc, err)
    assert lines[0] == "harness: none", lines[0]
    assert [ln.split(":")[0] for ln in lines[1:7]] == [
        f"verb {v}" for v in kit_const.VERBS
    ]
    guards: list[str] = [ln for ln in lines if ln.startswith("guard ")]
    assert len(guards) == 5 and len(lines) == 12, out
    assert all(re.match(r"guard \S+: advisory: \S", ln) for ln in guards), guards
    assert "enforced" not in out


def test_caps_claude_code_enforces_through_pre_tool() -> None:
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="claude-code")
    guards: list[str] = [ln for ln in out.splitlines() if ln.startswith("guard ")]
    assert rc == 0 and len(guards) == 5, out
    assert all(": enforced (pre-tool): " in ln for ln in guards), guards
    assert "verb ASK: the AskUserQuestion tool" in out


def test_caps_prints_the_rule_of_every_guard() -> None:
    """README: rk caps shows how each rule and guard works in this tool."""
    for name in caps.known():
        _, out, _ = rk(["caps"], TMP, RK_HARNESS=name)
        rules: dict[str, dict[str, str]] = caps.load(name)["guards"]
        for g in caps.GUARDS:
            line: str = next(
                x for x in out.splitlines() if x.startswith(f"guard {g}: ")
            )
            assert line.endswith(f": {rules[g]['rule']}"), (name, line)


def test_caps_unknown_harness_says_so_and_exits_0() -> None:
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="no-such-tool")
    first: str = out.splitlines()[0]
    assert rc == 0 and first.startswith("harness: none ("), out
    assert "RK_HARNESS=no-such-tool is not a known harness" in first, first
    assert "known: claude-code, codex, none" in first, first
    assert "enforced" not in out


def test_caps_notes_the_hooks_of_another_detected_harness() -> None:  # DB-237
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="none", CLAUDE_CODE_SESSION_ID="s")
    assert out.splitlines()[-1] == (
        "note: the claude-code hooks still enforce their guards; this list shows none")
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="claude-code", CODEX_THREAD_ID="t")
    assert out.splitlines()[-1] == (
        "note: the codex hooks still enforce their guards; this list shows "
        "claude-code")
    rc, out, _ = rk(["caps"], TMP, RK_HARNESS="codex")  # nothing detected: no note
    assert "note:" not in out and out.startswith("harness: codex\n"), out
    rc, out, _ = rk(["caps"], TMP, CODEX_THREAD_ID="t")  # detected = shown: no note
    assert "note:" not in out and out.startswith("harness: codex\n"), out


def test_caps_notes_the_opencode_hooks() -> None:  # 0.3.3 W2 note line
    rc, out, _ = rk(
        ["caps"], TMP, RK_HARNESS="claude-code", OPENCODE_SESSION_ID="ses_x"
    )
    assert out.splitlines()[-1] == (
        "note: the opencode hooks still enforce their guards; this list shows "
        "claude-code"), out


def test_caps_says_when_the_user_switched_the_sandbox_off() -> None:  # D-692
    """One line more, naming the rule that no longer holds; none with the switch on."""
    repo: Path = ledger_repo("switch")
    _, on, _ = rk(["caps"], repo, RK_HARNESS="codex")
    (repo / "pm" / "config.json").write_text('{"sandbox": "off"}', encoding="utf-8")
    rc, off, err = rk(["caps"], repo, RK_HARNESS="codex")
    assert rc == 0 and err == "" and off.startswith(on), (off, err)
    (line,) = off[len(on):].splitlines()
    assert line.startswith("note: guard teammate-line is switched off"), line
    assert "pm/config.json" in line and "the other guards hold" in line, line
    assert "switched off" not in on, on


def test_caps_with_an_argument_still_exits_0() -> None:
    rc, out, _ = rk(["caps", "--json"], TMP)
    assert rc == 0 and out.startswith("usage: rk caps"), out


def test_caps_survives_a_broken_file() -> None:
    saved: Path = caps.ADAPTERS
    broken: Path = TMP / "broken"
    broken.mkdir()
    (broken / "none.json").write_text("{", encoding="utf-8")
    caps.ADAPTERS = broken
    buf: io.StringIO = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            assert caps.main([]) == 0
        assert buf.getvalue().startswith("harness: none (no capability file"), buf
        assert caps.verb_line("none") == ""
    finally:
        caps.ADAPTERS = saved


# ---- R9: the verb line --------------------------------------------------------------


def test_verb_line_format_and_size() -> None:
    for name in caps.known():
        line: str = caps.verb_line(name)
        assert VERB_LINE_RE.fullmatch(line), line
        assert len(line.encode("utf-8")) <= 200, (name, len(line))
    assert caps.verb_line("claude-code") == (
        "verbs (claude-code): ASK=AskUserQuestion SPAWN=Agent MESSAGE=SendMessage "
        "ROSTER=ListAgents DONE=SendMessage WAIT=background-watch; forms: rk caps"
    )


def test_session_start_leads_with_the_verb_line_in_both_modes() -> None:
    repo: Path = ledger_repo("r9")
    for mode in ("start", "post"):
        rc, out, _ = rk(["session-start", "--mode", mode], repo, RK_HARNESS="none")
        first: str = out.splitlines()[0]
        assert rc == 0 and first == caps.verb_line("none"), (mode, out)
        assert "T-1" in out
    rc, out, _ = rk(["session-start"], repo, CLAUDE_CODE_SESSION_ID="abc")
    assert out.startswith("verbs (claude-code): "), out


def test_session_start_under_codex_prints_the_codex_verbs_first() -> None:
    repo: Path = ledger_repo("r9c")
    rc, out, _ = rk(["session-start"], repo, RK_HARNESS="codex")
    assert out.splitlines()[0] == (
        "verbs (codex): ASK=numbered-options SPAWN=spawn_agent MESSAGE=send_message "
        "ROSTER=list_agents DONE=report-file WAIT=wait_agent; forms: rk caps"), out


def test_session_start_under_opencode_prints_the_opencode_verbs_first() -> None:
    repo: Path = ledger_repo("r9o")
    rc, out, _ = rk(["session-start"], repo, RK_HARNESS="opencode")
    assert out.splitlines()[0] == (
        "verbs (opencode): ASK=question SPAWN=subagent MESSAGE=subagent:sessionID "
        "ROSTER=rk-list DONE=report-file WAIT=background-result; forms: rk caps"), out


def test_session_start_under_vibe_prints_the_vibe_verbs_first() -> None:
    repo: Path = ledger_repo("r9v")
    want: str = (
        "verbs (vibe): ASK=ask_user_question SPAWN=agents.spawn "
        "MESSAGE=agents.send_message ROSTER=agents.list DONE=report-file WAIT=wait; "
        "forms: rk caps")
    rc, out, _ = rk(
        ["session-start"], repo, VIBE_SESSION="1", CLAUDE_CODE_SESSION_ID="s"
    )
    assert out.splitlines()[0] == want, out
    rc, out, _ = rk(["session-start"], repo, RK_HARNESS="vibe")
    assert out.splitlines()[0] == want, out


def test_session_start_verb_line_counts_in_the_budget() -> None:
    repo: Path = ledger_repo("r9b")
    line: str = caps.verb_line("none")
    rc, plain, _ = rk(["session-start"], repo, RK_HARNESS="none")
    for budget in (len(plain) + 5, len(line) + 40, len(line) + 2):
        rc, out, _ = rk(
            ["session-start", "--budget", str(budget)], repo, RK_HARNESS="none"
        )
        assert rc == 0 and len(out) <= budget, (budget, len(out))
        assert out.startswith(line + "\n"), (budget, out)
    rc, out, _ = rk(["session-start", "--budget", "40"], repo, RK_HARNESS="none")
    assert rc == 0 and len(out) <= 40 and "verbs (" not in out, out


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


def test_session_start_outside_a_ledger_prints_nothing() -> None:
    bare: Path = TMP / "bare"
    bare.mkdir()
    rc, out, _ = rk(["session-start"], bare, RK_HARNESS="none")
    assert (rc, out) == (0, ""), out


def test_help_names_no_hook() -> None:
    rc, out, _ = rk(["session-start", "--help"], TMP)
    assert rc == 0 and "SessionStart hook" not in out, out
    assert "session start block" in out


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
