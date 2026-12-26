#!/usr/bin/env python3
"""Replay suite for `rk hook <event> vibe` (Mistral Vibe, 0.3.5 W2, W3, W5). Run:
python3 -I test_vibe_hook.py (PASS/FAIL per test). No Vibe runs.

The fixture test_vibe_fixtures-3.2.3.jsonl holds, per row, the `name`, the launcher
`event` and the `stdin` Vibe 3.2.3 hands the hook: recorded (notes/recon/
vibe-fixtures-3.2.3.jsonl, long texts cut), or written by hand in the recorded shape
(`"made": true`; no process.write call was recorded). Placeholders in string values:
`{ses<n>}` a lead's id (a UUID), `{child<n>}` a worker's (`child-` and 24 digits),
`{turn<n>}`, `{call<n>}`, `{proc<n>}`, resolved at load; `{cwd}` the test's folder and
`{store}` Vibe's session folder, resolved per call of `rec`.

Reuses the helpers of test_opencode_hook.py (`oc`) and test_codex_hook.py (`cx`). Every
run carries what a Vibe started from a Claude Code, Codex or opencode shell inherits
(INHERITED), runs in a folder that is no project (Vibe runs its hooks in a copy of the
plugin), and is swept for words of another harness (`sweep`)."""

from __future__ import annotations

import base64
import contextlib
import importlib.util
import io
import json
import os
import re
import shlex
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

HERE: Path = Path(__file__).resolve().parent
FIXTURE: Path = HERE / "test_vibe_fixtures-3.2.3.jsonl"


def _load_opencode() -> ModuleType:
    """test_opencode_hook.py as a module (its helpers, and `cx` in it)."""
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "test_opencode_hook", HERE / "test_opencode_hook.py"
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["test_opencode_hook"] = mod
    spec.loader.exec_module(mod)
    return mod


oc: ModuleType = _load_opencode()
cx: ModuleType = oc.cx
ledger_lines: ModuleType = oc.ledger_lines
hook_mod: ModuleType = cx.hook_mod
base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
guard_commit: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.commit"
)
hook_compact: ModuleType = importlib.import_module("research_kit.scripts.hook.handoff_files")
team: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.team")
vibe: ModuleType = importlib.import_module("research_kit.scripts.hook.vibe")
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")
LAUNCHER: Path = cx.PLUGIN / "hooks" / "rk-hook.sh"
IDS: dict[str, str] = {
    "ses": "01a270a7-0000-4000-8000-{:012d}", "child": "child-{:024d}",
    "turn": "turn-{:032d}", "call": "call{:05d}", "proc": "process-{:012d}",
}


def parse(raw: str) -> dict[str, dict[str, Any]]:
    """The rows of fixture text `raw`, by name, the id placeholders resolved."""
    return {r["name"]: r for r in map(json.loads, re.sub(
        r"\{(ses|child|turn|call|proc)([0-9]+)\}",
        lambda m: IDS[m[1]].format(int(m[2])), raw,
    ).splitlines())}


FIXTURES: dict[str, dict[str, Any]] = parse(FIXTURE.read_text(encoding="utf-8"))
# what each pre-tool row gives in a ledger repo: a part of the reason, or "" (no output)
WANT: dict[str, str] = {
    "bash": "", "read-file": "", "write-file": "", "edit": "", "process-start": "",
    "skill": "", "process-output": "", "list-configs": "", "spawn": "",
    "spawn-instructions": "", "wait": "", "agents-list": "", "child-bash": "",
    "send-message": "", "question": "", "made-forked-bash": "",
    "made-relative-write": "pm/ledger.jsonl and pm/STATUS.md are written only",
    "made-umlaut-write": "pm/ledger.jsonl and pm/STATUS.md are written only",
    "made-spawn-brief": "T-999 unknown",
    "made-type-text": "Deleting is off.", "made-type-base64": "Deleting is off.",
    "made-type-control": "", "made-child-type-text": "Hand it to the lead",
}
EMPTY_STORE: Path = cx.TMP / "nostore"  # Vibe's session folder, not there
HOOK_CWD: Path = cx.TMP / "plugin-copy"  # where Vibe runs the hook: no project
HOOK_CWD.mkdir()
# the stale ids and roots of the other three tools; Vibe sets PLUGIN_ROOT itself
INHERITED: dict[str, str] = {
    **oc.OC_INHERITED, "RK_PLUGIN_ROOT": oc.OC_INHERITED["PLUGIN_ROOT"],
    "PLUGIN_ROOT": str(cx.PLUGIN),
}
VIBE_VERBS: str = oc.caps.verb_line("vibe")
assert VIBE_VERBS, "caps.verb_line('vibe') is empty"
FOREIGN: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\b(?:claude|codex|opencode)\b"),
    re.compile(
        r"\bBash\b|\b(?:Edit|Write|Read|Grep|Glob)[ \t]+tool\b|CLAUDE[._A-Z]"
        r"|(?<![\w-])(?:" + "|".join(
            re.escape(w) for w in oc.CODEX_WORDS + oc.CLAUDE_WORDS
            if w not in VIBE_VERBS) + r")(?![\w-])"),
)


def sweep(text: str) -> None:
    """No word of another harness and nothing of the inherited environment in `text`."""
    for p in oc.CUT:
        text = text.replace(p, "<path>")
    for pat in FOREIGN:
        m: re.Match[str] | None = pat.search(text)
        assert m is None, f"foreign word {m and m[0]!r} in {text!r}"
    for leak in oc.LEAKS:
        assert leak not in text, f"the inherited {leak} leaked into {text!r}"


def rec(name: str, cwd: Path, store: Path = EMPTY_STORE) -> dict[str, Any]:
    """The stdin of row `name`, `{cwd}` and `{store}` filled in (a fresh copy)."""
    return json.loads(
        json.dumps(FIXTURES[name]["stdin"])
        .replace("{cwd}", json.dumps(str(cwd))[1:-1])
        .replace("{store}", json.dumps(str(store))[1:-1])
    )


def call(
    r: Path, tool: str, inp: dict[str, Any], child: bool = False
) -> dict[str, Any]:
    """A pre-tool stdin of the recorded shape calling Vibe's `tool` with `inp`."""
    d: dict[str, Any] = rec("child-bash" if child else "bash", r)
    d.update(tool_name=tool, tool_input=inp)
    return d


def sh(r: Path, cmd: str, child: bool = False) -> dict[str, Any]:
    return call(r, "file_system.bash", {"command": cmd}, child)


def spawn(r: Path, task: str, extra: str = "", child: bool = False) -> dict[str, Any]:
    return call(r, "agents.spawn", {
        "name": "jr1", "config_name": "rk:junior", "message": oc.brief(task) + extra,
    }, child)


def run(
    args: list[str], stdin: str, launcher: bool = False, **extra: str
) -> subprocess.CompletedProcess[str]:
    """`rk hook <args>` (or the launcher with them) as Vibe starts it, the inherited
    variables set (`extra` over them)."""
    argv: list[str] = (
        [cx.BASH, str(LAUNCHER)] if launcher else [sys.executable, "-I", str(cx.RK),
                                                   "hook"]
    )
    return subprocess.run(
        [*argv, *args], cwd=HOOK_CWD, input=stdin, capture_output=True, text=True,
        timeout=120, check=False, env=cx.base_env(**{
            **INHERITED, "RK_HARNESS": "vibe", "RK_VIBE_PID": str(os.getpid()), **extra,
        }),
    )


def vb(
    event: str, stdin: dict[str, Any], launcher: bool = False, **extra: str
) -> dict[str, Any]:
    """What Vibe gets: the one JSON object, {} for no output. Asserts exit 0, a silent
    stderr, Vibe's keys only, an untouched inherited repo, and sweeps each text."""
    repo: Path = Path(INHERITED["CLAUDE_PROJECT_DIR"])
    before: dict[str, tuple[int, str]] = oc.snapshot(repo)
    p: subprocess.CompletedProcess[str] = run(
        [event] if launcher else [event, "vibe"], json.dumps(stdin), launcher, **extra)
    assert (p.returncode, p.stderr) == (0, ""), (event, p.returncode, p.stderr)
    assert oc.snapshot(repo) == before, f"{event} changed the inherited repo"
    if not p.stdout:
        return {}
    out: Any = json.loads(p.stdout)
    assert isinstance(out, dict) and out, p.stdout
    if event == "pre-tool":
        assert list(out) == ["decision", "reason"] and out["decision"] == "deny", out
        sweep(out["reason"])
        return out
    assert set(out) <= {"hook_specific_output", "system_message"}, out
    if "hook_specific_output" in out:
        assert list(out["hook_specific_output"]) == ["additional_context"], out
        sweep(out["hook_specific_output"]["additional_context"])
    sweep(out.get("system_message", ""))
    return out


def why(stdin: dict[str, Any], launcher: bool = False, **extra: str) -> str:
    """The reason of a refused call, "" when it passes."""
    return str(vb("pre-tool", stdin, launcher, **extra).get("reason", ""))


def context(out: dict[str, Any]) -> str:
    return str(out.get("hook_specific_output", {}).get("additional_context", ""))


def vibe_dir(cache: Path) -> Path:
    return cache / "research-kit" / "vibe"


def recorded(cache: Path, pid: int | None = None) -> dict[str, str] | None:
    """The content of the session record of `pid` (this runner's), None without one."""
    f: Path = vibe_dir(cache) / f"{pid or os.getpid()}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def new_cache() -> Path:
    return Path(tempfile.mkdtemp(prefix="cache-", dir=cx.TMP))


def set_count(store: Path, n: object, generation: str = "0000000000000285") -> None:
    """Vibe's session store with `compaction_count` n (shape of a 3.2.3 store)."""
    d: Path = store / "generations" / generation
    d.mkdir(parents=True, exist_ok=True)
    (d / "checkpoint.json").write_text(
        json.dumps({"checkpoint_version": 1, "compaction_count": n}), encoding="utf-8")
    (store / "CURRENT").write_text(json.dumps({
        "store_format": "mistral.vibe.unified-session-store/v1",
        "generation": generation,
    }), encoding="utf-8")


# ---- tests ---------------------------------------------------------------------


def test_replay_recorded_inputs() -> None:
    for launcher in (False, True):
        r: Path = cx.ledger_repo()
        (r / "Müller" / "pm").mkdir(parents=True)
        (r / "Müller" / "pm" / "ledger.jsonl").write_text("", encoding="utf-8")
        (r / "Müller" / ".git").mkdir()  # a repo of its own
        for name, want in WANT.items():
            got: str = why(rec(name, r), launcher)
            assert (want in got) if want else got == "", (name, launcher, got)
        for name in ("start", "start-clear"):
            assert "verbs (vibe)" in context(vb("start", rec(name, r), launcher)), name
        for name in ("prompt", "child-prompt", "made-prompt-context"):
            assert context(vb("prompt", rec(name, r), launcher, RK_BIN=str(cx.STUB))
                           ) == ("STUB pointers" if name == "prompt" else ""), name
    for name in WANT:  # no ledger: only a delete is refused
        if name not in ("made-relative-write", "made-umlaut-write"):
            got = why(rec(name, cx.NOLEDGER))
            assert bool(got) is (name in ("made-type-text", "made-type-base64")), name


def test_asks_are_denied_with_the_vibe_line() -> None:
    assert base.VIBE_ASK == (
        "Vibe hooks cannot ask: the user runs this line in their own terminal.")
    r: Path = cx.ledger_repo()
    for cmd in ("git worktree remove x", "git branch -d x", "git reset --hard",
                "rk teardown T-1 --run", oc.UNREAD):
        got: str = why(sh(r, cmd))
        assert got.endswith(" " + base.VIBE_ASK), (cmd[:60], got[-300:])
        assert "approve it" not in got, got[-300:]
    for cmd in oc.LONG_ASKS:  # T-781: split it, no run by the user
        assert oc.plain_way(why(sh(r, cmd)), cmd), cmd[:60]
    waste: str = f'bash {shlex.quote(base.shipped("waste.sh"))} lead "old" a.txt'
    assert why(sh(r, waste)) == ""  # D-460: the lead asked first
    assert why(sh(r, waste, child=True)).startswith(hook_const.TO_WASTE)
    changed: Path = cx.changed_repo()  # DB-260; K3: process.start's cwd is the folder
    line: dict[str, Any] = {"command": "git checkout a.txt"}  # a path only there
    assert why(call(cx.NOLEDGER, "process.start", line)) == ""
    assert why(call(cx.NOLEDGER, "process.start", {**line, "cwd": f" {changed} "})) == (
        "overwrites the uncommitted changes in a.txt for good; keeps the commits. "
        + base.VIBE_ASK)


def typed(r: Path, text: str, b64: bool = False, child: bool = False) -> dict[str, Any]:
    inp: dict[str, Any] = (
        {"bytesBase64": base64.b64encode(text.encode("utf-8")).decode("ascii")}
        if b64 else {"text": text})
    return call(r, "process.write", {"processId": "p", **inp}, child)


def test_process_write() -> None:
    r: Path = cx.ledger_repo()
    ctrl: dict[str, Any] = {"processId": "p", "control": ["ctrl_c"]}
    for b64 in (False, True):
        assert why(typed(r, "y\n", b64, child=True)) == vibe.VIBE_TYPED
        for text in ("y\n", "it's done\n", "\x03", "git status\n", "echo é\n",
                     "print('a')\n", "\x1b[A", "\x1bOA"):  # the last two: arrow up
            assert why(typed(r, text, b64)) == "", (text, b64)
            assert why(typed(cx.NOLEDGER, text, b64, child=True)) == "", (text, b64)
        # a control key, an arrow key or a bracketed paste before the word does not hide
        # it; \r is the Enter key
        for text in ("rm -rf x", "ls\nrm x\n", "ls\rrm x\r", "\x15rm x", "\x03rm x",
                     "\brm x", "\x7frm x", "\x1b[Arm x", "\x1bOArm x",
                     "\x1b[200~rm -rf x\x1b[201~", "\x1b[;rm x"):
            for where in (r, cx.NOLEDGER):
                assert why(typed(where, text, b64)).startswith(
                    hook_const.TO_WASTE), (text, b64)
        # an open quote makes the text unreadable: then a delete word alone decides,
        # also in a harmless sentence (the cost); without one it passes
        for text in ("rm -rf x; echo it's\n", "it's done\nrm -rf x\n", "it's clean\n"):
            for where in (r, cx.NOLEDGER):
                assert why(typed(where, text, b64)).startswith(
                    hook_const.TO_WASTE), (text, b64)
        for text in ("it's done", "don't", "y"):
            assert why(typed(r, text, b64)) == "", (text, b64)
        assert "written only by the ledger tool" in why(
            typed(r, "echo x > pm/ledger.jsonl\n", b64))
        assert why(typed(cx.NOLEDGER, "echo x > pm/ledger.jsonl\n", b64)) == ""
        assert why(typed(r, "git reset --hard\n", b64)).endswith(base.VIBE_ASK)
    for child in (False, True):
        assert why(call(r, "process.write", ctrl, child)) == "", child
    for bad in ("%%%", "cm0", "/w=="):  # no base64, cut off, no UTF-8 (0xff)
        for child in (False, True):
            got: str = why(call(cx.NOLEDGER, "process.write", {
                "processId": "p", "bytesBase64": bad}, child))
            assert got == vibe.VIBE_BYTES, (bad, got)


def test_a_question_waits_for_a_search() -> None:  # D-640
    r: Path = cx.ledger_repo()
    oc.add_rows(r, cx.event(2, "D-1", "decision", "tea is served at four", "done"))
    cache: dict[str, str] = {"XDG_CACHE_HOME": str(new_cache())}
    # a repo in use has its index: without one a prompt of weekly files says so
    assert cx.run_rk(["list"], r, **cache).returncode == 0
    ask: dict[str, Any] = rec("question", r)
    sid: str = ask["session_id"]

    def says(text: str, **more: str) -> None:  # a message to the session
        d: dict[str, Any] = {**rec("prompt", r), "session_id": sid, "prompt": text}
        assert vb("prompt", {**d, **more}, **cache) == {}, text

    def find() -> None:  # rk in Vibe's shell, a child of this runner
        p: subprocess.CompletedProcess[str] = cx.run_rk(
            ["find", "tea"], r, VIBE_SESSION="1", CODEX_THREAD_ID="codex-parent",
            **cache)
        assert p.returncode == 0 and "D-1" in p.stdout, p

    assert why(ask, **cache) == ""  # no message seen yet
    for launcher in (False, True):
        says("go")
        got: str = why(ask, launcher, **cache)
        assert got.startswith("[rk lookup] The user has NOT seen this question"), got
        assert why(ask, launcher, **cache) == ""  # the same call passes
    says("go")
    find()
    assert why(ask, **cache) == ""
    for line in ("inforce tea", "search tea", "trace D-1", "story", "list", "show D-1"):
        says("go")
        assert cx.run_rk(line.split(), r, VIBE_SESSION="1", **cache).returncode == 0
        assert (why(ask, **cache) == "") is (line[:2] not in ("li", "sh")), line
    # another session's message, a worker's answer: no message of the user, no new turn
    says(f'<session_message from_session_id="{IDS["child"].format(1)}">\ndone, see x')
    says("", input_kind="context", context="DONE report.md")
    assert why(ask, **cache) == ""
    says("go")
    child: dict[str, Any] = call(r, ask["tool_name"], ask["tool_input"], child=True)
    assert why(child, **cache) == ""
    # the id a search in Vibe's shell counts for is another one, or not known: no stop
    assert why(ask, RK_SESSION_ID="other", **cache) == ""
    assert why(ask, RK_VIBE_PID="", **cache) == ""
    assert why(ask, XDG_CACHE_HOME=str(cx.RK)) == ""  # a file: no record is kept
    # rk late, crashed, missing
    slow: Path = cx.wrapper("slow", "sleep 30\n")
    assert why(ask, RK_BIN=str(slow), RK_RECALL_WAIT="0.2", **cache) == ""
    assert why(ask, RK_BIN=str(cx.wrapper("bad", "exit 3\n")), **cache) == ""
    assert why(ask, True, RK_BIN="", HOME=str(cx.TMP / "nohome"), **cache) == ""
    assert why(ask, RK_SESSION_ID=sid, **cache)  # control: none of these used it up


def test_prompt_after_compaction() -> None:  # W5, D-511
    r: Path = cx.ledger_repo()
    store: Path = Path(tempfile.mkdtemp(prefix="store-", dir=cx.TMP))
    cache: Path = new_cache()
    ask: dict[str, Any] = rec("prompt", r, store)
    kept: Path = vibe_dir(cache) / f"count-{ask['session_id']}.json"

    def prompt(d: dict[str, Any]) -> str:
        return context(vb("prompt", d, XDG_CACHE_HOME=str(cache), RK_BIN=str(cx.STUB)))

    def count() -> dict[str, int]:
        return json.loads(kept.read_text(encoding="utf-8"))

    assert prompt(ask) == "STUB pointers" and not kept.exists()  # no store: silent
    set_count(store, 1)
    assert prompt(ask) == "STUB pointers"  # nothing kept yet: an old session
    assert count() == {"count": 1} and not oc.autos(r)
    set_count(store, 2, "0000000000000300")
    said: str = prompt(ask)
    assert said.startswith("[surviving-compaction] Context was just compacted"), said
    assert said.endswith("\nSTUB pointers"), said
    files: set[Path] = oc.autos(r)
    assert len(files) == 1 and next(iter(files)).name in said, (files, said)
    assert "State file written now, after the compaction" in said, said
    assert "as of the compact" not in said and "hook (stamp" not in said, said
    assert count() == {"count": 2}
    assert prompt(ask) == "STUB pointers" and oc.autos(r) == files  # told once
    set_count(store, 0)  # a rewind starts again
    assert prompt(ask) == "STUB pointers" and count() == {"count": 0}
    set_count(store, 1)
    oc.handoff_file(r, oc.token(r, ask["session_id"]))
    turn: dict[str, Any] = rec("made-prompt-context", r, store)  # a worker's answer
    said = prompt(turn)
    assert "run the Resume steps of rk guide compaction" in said, said
    assert "STUB" not in said and count() == {"count": 1}, said
    for bad in ("text", True, -1, None):
        set_count(store, bad)
        assert prompt(ask) == "STUB pointers" and count() == {"count": 1}, bad
    set_count(store, 9, "0000000000000009")
    for text in ("{", "[]", "{}", json.dumps({"generation": 9}),
                 json.dumps({"generation": "../generations/0000000000000009"})):
        (store / "CURRENT").write_text(text, encoding="utf-8")
        assert prompt(ask) == "STUB pointers" and count() == {"count": 1}, text

    def start() -> None:
        assert "just compacted" not in context(
            vb("start", rec("start", r, store), XDG_CACHE_HOME=str(cache)))

    # compacted, quit, resumed (D-524): the start says nothing and leaves the kept
    # count, the next prompt announces it, once
    assert rec("start", r)["session_id"] == ask["session_id"]
    set_count(store, 5)
    for _ in range(2):
        start()
        assert count() == {"count": 1}
    assert "run the Resume steps of rk guide compaction" in prompt(ask)
    assert count() == {"count": 5} and prompt(ask) == "STUB pointers"
    start()  # announced already: the next resume is silent
    assert prompt(ask) == "STUB pointers"
    set_count(store, 2)  # a rewind before the resume: stored, silent
    start()
    assert count() == {"count": 2} and prompt(ask) == "STUB pointers"
    kept.unlink()  # an old session with nothing kept: stored, silent
    set_count(store, 5)
    start()
    assert count() == {"count": 5} and prompt(ask) == "STUB pointers"
    os.utime(kept, (0, 0))  # each prompt writes it: a session in use is not pruned
    assert prompt(ask) == "STUB pointers" and kept.stat().st_mtime > 0
    # the count cannot be kept: silent, not the same text with every prompt
    set_count(store, 6)
    kept.parent.chmod(0o500)
    try:
        if not os.access(kept.parent, os.W_OK):  # root writes anyway
            assert prompt(ask) == "STUB pointers"
        else:
            print("left out: a count that cannot be kept: chmod stops no write here")
    finally:
        kept.parent.chmod(0o700)


def test_a_changed_number_is_told_in_every_tool() -> None:  # T-501
    """A pull brings a second T-1. The hook's own rk repairs it with its stderr
    dropped; the agent of each tool reads it at the session start, else with the next
    prompt, once. A teammate's prompt does not use it up."""
    say: str = 'two entries were T-1: "of B" (added later) is now T-2'

    def said(tool: str, event: str, r: Path, cache: Path, **more: str) -> str:
        env: dict[str, str] = {"XDG_CACHE_HOME": str(cache)}
        if tool == "vibe":
            return context(vb(event, {**rec(event, r), **more}, **env))
        d: dict[str, Any] = {**(oc if tool == "opencode" else cx).rec(event, r), **more}
        if tool == "opencode":
            return oc.oc(event, d, **env)
        return cx.hook(event, d, tool, **env, CLAUDE_PROJECT_DIR=str(r))

    for tool in ("claude-code", "codex", "opencode", "vibe"):
        for event in ("start", "prompt"):
            r: Path = cx.ledger_repo()
            cache: Path = new_cache()
            if event == "prompt":  # the session runs when the pull comes
                assert say not in said(tool, "start", r, cache), tool
            oc.add_rows(r, cx.event(2, "T-1", "task", "of B", "open", "S-1"))
            if tool != "vibe" and event == "prompt":
                assert say not in said(tool, event, r, cache, agent_id="a1"), tool
            assert said(tool, event, r, cache).count(say) == 1, (tool, event)
            for again in ("start", "prompt"):
                assert say not in said(tool, again, r, cache), (tool, event, again)


def test_inherited_env_changes_nothing() -> None:  # Review Focus 1
    r: Path = cx.ledger_repo()  # each `vb` call carries INHERITED already
    bare: Path = Path(tempfile.mkdtemp(dir=cx.TMP))
    ledger: dict[str, Any] = {"file_path": "pm/ledger.jsonl"}
    assert vb("start", rec("start", bare), CLAUDE_PROJECT_DIR=str(r)) == {}
    assert why(call(bare, "file_system.edit", ledger), CLAUDE_PROJECT_DIR=str(r)) == ""
    assert why(call(r, "file_system.edit", ledger), CLAUDE_PROJECT_DIR=str(bare))
    # an inherited id is not this session: not in the start block, and not for an
    # input that names no session
    stale: dict[str, str] = dict.fromkeys(kit_const.SID_CHAIN, "stale-parent")
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["stage-claim", "S-1"], r, RK_SESSION_ID="stale-parent")
    assert p.returncode == 0, p.stderr
    for extra in (stale, {**stale, "VIBE_SESSION": "1"}):
        out: str = context(vb("start", rec("start", r), **extra))
        assert "S-1 claimed by stale-pa" in out, out
    nameless: dict[str, Any] = spawn(r, "T-1")
    del nameless["session_id"]
    assert why(nameless, **stale) == ""
    assert cx.last_event(r)["id"] == "T-1" and "sid" not in cx.last_event(r)
    # rk handoff snapshot in Vibe's shell: the project is the current folder
    p = cx.run_rk(["handoff", "snapshot"], r, VIBE_SESSION="1",
                  CLAUDE_PROJECT_DIR=str(cx.NOLEDGER))
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert Path(p.stdout.strip()).parent.resolve() == cx.compact_dir(r).resolve()
    cache: Path = new_cache()
    vibe_dir(cache).mkdir(parents=True)
    ended: Path = vibe_dir(cache) / f"{'9' * 30}.json"  # no process has such a pid
    ended.write_text('{"session": "old"}', encoding="utf-8")
    vb("start", rec("start", r), XDG_CACHE_HOME=str(cache))
    assert not ended.exists()
    p = cx.run_rk(["handoff", "snapshot"], r, VIBE_SESSION="1",
                  XDG_CACHE_HOME=str(cache))
    assert rec("start", r)["session_id"][:8] in Path(p.stdout.strip()).name, p


def test_odd_input_is_silent() -> None:  # Review Focus 4
    r: Path = cx.ledger_repo()
    shapes: list[Any] = [{}, [], "x", None, {"cwd": str(r)}]
    texts: list[str] = ["", "{", '{"tool_name": "file_system.bash"', *map(
        json.dumps, shapes)]
    for event in ("start", "prompt", "pre-tool"):
        for text in texts:
            if event == "start" and text == texts[-1]:
                continue  # a start with a project is a start
            p: subprocess.CompletedProcess[str] = run([event, "vibe"], text)
            assert (p.returncode, p.stdout, p.stderr) == (0, "", ""), (event, text, p)
    other: tuple[Any, ...] = ("vibe.todo", "Bash", "Edit", "shell", "", None, 7)
    for tool in (*hook_const.VIBE_TOOLS, *other):
        for inp in (None, "rm x", [], {}, {"command": 1, "text": 2, "file_path": 3}):
            d: dict[str, Any] = {**rec("bash", r), "tool_name": tool, "tool_input": inp}
            assert vb("pre-tool", d) == {}, (tool, inp)
            d.pop("tool_input")
            assert vb("pre-tool", d) == {}, tool
    rm: dict[str, Any] = {"command": "rm x", "file_path": "pm/ledger.jsonl"}
    for tool in ("vibe.todo", "Bash", "Write", "shell", "", None):
        assert vb("pre-tool", call(r, tool, rm)) == {}, tool  # no tool of the table


def test_launcher_without_rk_refuses_edits_and_shell_lines() -> None:  # D-537
    """The launcher's own refusals (no rk anywhere): an edit and every shell line
    or typed text but a plain read, each with the install line; a plain read and a
    read tool pass; the start notice leads with the install line."""
    r: Path = cx.ledger_repo()
    none: dict[str, str] = {"RK_BIN": "", "HOME": str(cx.TMP / "nohome")}
    head: str = "[research-kit] rk is not installed: ask the user to run"
    tail: str = " and the start block and decision pointers are off."
    for d in (sh(r, "rm x"), typed(r, "rm x\n"), sh(r, "git worktree remove x"),
              call(r, "file_system.edit", {"file_path": "README.md"})):
        # D-555: the install line, then the way to turn the plugin off, then rk's tail
        reply: str = why(d, launcher=True, **none)
        assert head in reply and reply.endswith(tail), d
        assert "turn research-kit off: delete the link ~/.vibe/plugins/research-kit" in reply
    for d in (sh(r, "git status"), call(r, "file_system.read_file", {"path": "x"})):
        assert vb("pre-tool", d, launcher=True, **none) == {}, d
    start: dict[str, Any] = vb("start", rec("start", r), launcher=True, **none)
    assert start["system_message"].startswith(head), start
    assert "turn research-kit off: delete the link" in start["hook_specific_output"]["additional_context"]
    # an rk that exits 2 on the second word (0.3.4): the same refusals
    old: Path = cx.wrapper("rk034", "cat >/dev/null; [ $# -le 2 ] || exit 2\n")
    assert why(sh(r, "rm x"), launcher=True, RK_BIN=str(old)).startswith(
        "rk does not run, so this hook refuses every edit")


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
    sys.exit(cx.run_suite(main))
