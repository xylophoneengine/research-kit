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
hook_mod: ModuleType = cx.hook_mod
base: ModuleType = importlib.import_module("research_kit.scripts.hook.base")
guard_commit: ModuleType = importlib.import_module(
    "research_kit.scripts.hook.guard.commit"
)
hook_compact: ModuleType = importlib.import_module("research_kit.scripts.hook.compact")
team: ModuleType = importlib.import_module("research_kit.scripts.hook.guard.team")
vibe: ModuleType = importlib.import_module("research_kit.scripts.hook.vibe")
hook_const: ModuleType = importlib.import_module("research_kit.scripts.hook.constants")
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")
LAUNCHER: Path = cx.PLUGIN / "hooks" / "rk-hook.sh"
NO_PARENTS: str = "rk finds Vibe's process with ps, which Windows has not"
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


def test_fixture_is_neutral_and_complete() -> None:
    raw: str = FIXTURE.read_text(encoding="utf-8")
    for bad in ("/Users/", "/private/", "/var/", "/tmp/", "$HOME", "$REPO", "/home/"):
        assert bad not in raw, bad
    assert re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-|child-[0-9a-f]{24}", raw) == []
    assert re.search(r"\{(?:ses|child|turn|call|proc)[0-9]+\}", json.dumps(
        FIXTURES)) is None
    assert len(raw.splitlines()) == len(FIXTURES)
    tools: set[str] = set()
    for name, r in FIXTURES.items():
        made: bool = name.startswith("made-")
        assert list(r) == ["name", "event", *(["made"] if made else []), "stdin"], name
        assert r.get("made", True) is True, name
        s: dict[str, Any] = r["stdin"]
        assert s["hook_event_name"] == {
            "start": "session_start", "prompt": "pre_agent", "pre-tool": "pre_tool",
        }[r["event"]], name
        assert name.removeprefix("made-").startswith("child-") is s[
            "session_id"].startswith("child-"), name
        if r["event"] == "pre-tool":
            tools.add(s["tool_name"])
    assert set(hook_const.VIBE_TOOLS) <= tools, set(hook_const.VIBE_TOOLS) - tools
    assert set(WANT) == {n for n, r in FIXTURES.items() if r["event"] == "pre-tool"}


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


def test_guards_match_claude_code() -> None:  # anti-goal: no second copy of a rule
    named: tuple[tuple[str, str], ...] = (
        ("ask the user first (the ask_user_question tool), then run it.",
         "it asks the user."),
        ("the write_file or edit tool", "the Write tool"),
        ("the fix is by hand, outside the agent, so ask the user.",
         "the fix is by hand outside Claude, so ask the user."),
        (" " + base.VIBE_ASK, ""),
    )
    v: Path = cx.ledger_repo()
    c: Path = cx.ledger_repo()
    record: str = "pm/stages/01-software-demo/LEDGER.md"
    rows: list[tuple[str, str, dict[str, Any], str]] = [
        ("file_system.bash", "Bash", {"command": cmd}, want) for cmd, want in (
            ("rm x", "deny"), ("echo x > pm/ledger.jsonl", "deny"), ("ls", "none"),
            ("git clean -fd", "deny"), ("touch notes.txt", "none"),
            ("git worktree remove x", "ask"), ("git commit -m 'T-1: x'", "none"),
            ("git add pm/ledger.jsonl && git commit -m x", "deny"),
        )
    ] + [
        (vt, ct, {"file_path": p}, want)
        for vt, ct in (("file_system.write_file", "Write"),
                       ("file_system.edit", "Edit"))
        for p, want in (("pm/ledger.jsonl", "deny"), ("pm/STATUS.md", "deny"),
                        ("pm/inbox.jsonl", "deny"), (record, "deny"), ("new", "none"))
    ] + [("process.start", "Bash", {"command": "rm x"}, "deny")] + [
        ("agents.spawn", "Agent", {"prompt": oc.brief(t), "message": oc.brief(t)}, want)
        for t, want in (("T-999", "deny"), ("T-1", "none"))
    ]
    for tool, cc_tool, inp, want in rows:
        got: str = why(call(v, tool, inp))
        ctl: str = oc.cc(oc.cc_tool(c, cc_tool, inp))
        assert cx.decision(ctl) == want, (tool, inp, ctl)
        assert bool(got) is (want != "none"), (tool, inp, got)
        if got:
            for ours, theirs in named:
                got = got.replace(ours, theirs)
            assert got == cx.reason(ctl), (tool, inp, got)
    # a commit that names no task passes; Vibe has no place for Claude Code's hint
    commit: dict[str, Any] = {"command": "git commit -m x"}
    assert guard_commit.COMMIT_HINT in oc.cc(oc.cc_tool(c, "Bash", commit))
    assert vb("pre-tool", call(v, "file_system.bash", commit)) == {}


def test_asks_are_denied_with_the_vibe_line() -> None:
    assert base.VIBE_ASK == (
        "Vibe hooks cannot ask: the user runs this line in their own terminal.")
    r: Path = cx.ledger_repo()
    for cmd in ("git worktree remove x", "git branch -d x", "git reset --hard",
                "rk teardown T-1 --run", oc.UNREAD):
        got: str = why(sh(r, cmd))
        assert got.endswith(" " + base.VIBE_ASK), (cmd[:60], got[-300:])
        assert "approve it" not in got, got[-300:]
    waste: str = f'bash {shlex.quote(base.shipped("waste.sh"))} lead "old" a.txt'
    assert why(sh(r, waste)) == ""  # D-460: the lead asked first
    assert why(sh(r, waste, child=True)).startswith(hook_const.TO_WASTE)
    changed: Path = cx.changed_repo()  # DB-260; K3: process.start's cwd is the folder
    line: dict[str, Any] = {"command": "git checkout a.txt"}  # a path only there
    assert why(call(cx.NOLEDGER, "process.start", line)) == ""
    assert why(call(cx.NOLEDGER, "process.start", {**line, "cwd": f" {changed} "})) == (
        "overwrites the uncommitted changes in a.txt for good; keeps the commits. "
        + base.VIBE_ASK)


def test_forked_lead_is_the_lead() -> None:  # Review Focus 2
    r: Path = cx.ledger_repo()
    cache: Path = new_cache()
    d: dict[str, Any] = rec("made-forked-bash", r)
    assert d["parent_session_id"] and "git commit" in d["tool_input"]["command"]
    assert vb("pre-tool", d, XDG_CACHE_HOME=str(cache)) == {}
    assert recorded(cache) == {"session": d["session_id"]}
    s: dict[str, Any] = {**spawn(r, "T-999"), "session_id": d["session_id"],
                         "parent_session_id": d["parent_session_id"]}
    assert "T-999 unknown" in why(s)
    # an agent_id key is no sign either: Vibe sends none
    assert "T-999 unknown" in why({**s, "agent_id": "a1"})


def test_child_rules() -> None:
    r: Path = cx.ledger_repo()
    cache: Path = new_cache()
    d: dict[str, Any] = sh(r, "touch notes.txt", child=True)
    assert why(d, XDG_CACHE_HOME=str(cache)) == team._team_text(
        "`touch notes.txt` (a write outside the temp folder)"
    )
    assert recorded(cache) == {"session": d["parent_session_id"]}
    assert why(sh(r, "git status", child=True)) == ""
    away: str = tempfile.mkdtemp(dir=cx.TMP)
    out: dict[str, Any] = call(r, "process.start", {"command": "git status",
                                                    "cwd": away}, child=True)
    # the folder of the line counts
    assert why(out) == team._team_text("`git status`")
    assert why(sh(cx.NOLEDGER, "touch notes.txt", child=True)) == ""
    assert why(spawn(r, "T-999", child=True)) == ""  # only the lead hands out work
    assert "gets no prompt" in why(sh(r, "git worktree remove x", child=True))
    # a worker of a worker: its parent is no lead, so the record stays as it is
    deep: dict[str, Any] = {**d, "parent_session_id": "child-" + "9" * 24}
    vb("pre-tool", deep, XDG_CACHE_HOME=str(cache))
    assert recorded(cache) == {"session": d["parent_session_id"]}


def test_brief_in_message_or_instructions() -> None:
    r: Path = cx.ledger_repo()
    for inp in ({"message": oc.brief("T-999")},
                {"instructions": "You are a worker.", "message": oc.brief("T-999")},
                {"instructions": oc.brief("T-999"), "message": "go"}):
        got: str = why(call(r, "agents.spawn", {"name": "a", **inp}))
        assert "T-999 unknown" in got, (inp, got)
    ok: dict[str, Any] = spawn(r, "T-1")
    assert why(ok) == ""
    ev: dict[str, Any] = cx.last_event(r)
    assert (ev["id"], ev["f"]["status"]) == ("T-1", "running"), ev
    assert ev["sid"] == ok["session_id"], ev  # not an inherited id
    assert why(spawn(cx.NOLEDGER, "T-999")) == ""


def test_send_message_is_a_follow_up() -> None:  # D-499
    r: Path = cx.ledger_repo()
    oc.add_rows(r, cx.event(2, "T-2", "task", "staged work", "staged", "S-1"),
                cx.event(3, "T-3", "task", "closed work", "done", "S-1"))

    def send(task: str) -> dict[str, Any]:
        return call(r, "agents.send_message", {
            "agent_path": "/root/jr1", "message": oc.brief(task)})

    before: bytes = (r / "pm" / "ledger.jsonl").read_bytes()
    assert why(send("T-2")) == ""
    assert (r / "pm" / "ledger.jsonl").read_bytes() == before  # still staged
    assert "T-3 is done" in why(send("T-3"))
    assert why(send("T-1")) == "" and oc.status(r, "T-1") == "running"
    assert why(spawn(r, "T-2")) == "" and oc.status(r, "T-2") == "running"  # control


def test_report_name_is_advisory() -> None:
    r: Path = cx.ledger_repo()
    assert why(spawn(r, "T-1", "write REPORT.md")) == ""
    assert "REPORT.md" in cx.reason(oc.cc(oc.cc_tool(r, "Agent", {  # control
        "prompt": oc.brief("T-1") + "write REPORT.md"})))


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
    if cx.stand.WINDOWS:
        print(f"left out: a search from Vibe's shell counts: {NO_PARENTS}")
    else:
        says("go")
        find()
        assert why(ask, **cache) == ""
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


def test_relative_and_home_paths() -> None:
    r: Path = cx.ledger_repo()
    (r / "lnk").symlink_to(Path("pm/ledger.jsonl"))
    for tool in ("file_system.write_file", "file_system.edit"):
        for cwd, path in ((r / "pm", "ledger.jsonl"), (r, "lnk"), (r, "~/lnk"),
                          (r / "pm" / "stages", "../ledger.jsonl")):
            d: dict[str, Any] = call(cwd, tool, {"file_path": path})
            assert "written only by the ledger tool" in why(d, HOME=str(r)), path
        assert why(call(r / "pm", tool, {"file_path": "notes.md"})) == ""
        for path in (" pm/ledger.jsonl", "pm/ledger.jsonl\n"):  # Vibe strips an edit's
            for child in (False, True):
                assert "written only by the ledger tool" in why(
                    call(r, tool, {"file_path": path}, child)), (tool, path, child)
        conf: dict[str, Any] = {"file_path": "pm/config.json"}  # D-692: the user's
        assert "the user decides" in why(call(r, tool, conf, True)), tool
        assert why(call(r, tool, conf)) == "", tool


def test_edit_uses_up_no_pointers() -> None:  # V11
    r: Path = cx.ledger_repo()
    log: Path = cx.TMP / "rk-calls.txt"
    rk: Path = cx.wrapper("log", f'echo "$1" >> "{log}"\n' + cx.STUB_BODY)
    assert why(rec("edit", r), RK_BIN=str(rk)) == ""
    assert not log.exists(), log.read_text(encoding="utf-8")
    cx.hook("pre-tool", oc.cc_tool(r, "Edit", {"file_path": "a.txt"}), "claude-code",
            CLAUDE_PROJECT_DIR=str(r), RK_BIN=str(rk))
    assert log.read_text(encoding="utf-8") == "pointers\n"  # control


def test_start_output() -> None:
    r: Path = cx.ledger_repo()
    v: str = json.loads((cx.PLUGIN / ".claude-plugin" / "plugin.json").read_text(
        encoding="utf-8"))["version"]
    out: dict[str, Any] = vb("start", rec("start", r))
    assert out["system_message"] == f"research-kit {v}: session start block loaded"
    assert "a shell call keeps no shell state" in context(out), out
    assert "ASK=ask_user_question SPAWN=agents.spawn" in context(out), out
    assert vb("start", rec("start", cx.NOLEDGER)) == {}  # no block, no claim of one
    old: Path = cx.kit_copy(Path(tempfile.mkdtemp(dir=cx.TMP)), "0.0.1")
    out = vb("start", rec("start", r), PLUGIN_ROOT=str(old))
    assert "the plugin is 0.0.1 but rk is" in context(out), out
    assert out["system_message"].startswith("research-kit 0.0.1: "), out
    out = vb("start", rec("start", r), RK_BIN=str(cx.TMP / "gone"), HOME=str(cx.TMP))
    assert out["system_message"] == hook_const.INSTALL, out  # not "loaded"
    assert hook_const.INSTALL in context(out), out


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


def test_session_record() -> None:  # W3, K1
    r: Path = cx.ledger_repo()
    cache: Path = new_cache()
    env: dict[str, str] = {"XDG_CACHE_HOME": str(cache)}
    d: dict[str, Any] = rec("skill", r)  # a tool with no rule is recorded too
    assert vb("pre-tool", d, **env) == {}
    assert recorded(cache) == {"session": d["session_id"]}
    f: Path = vibe_dir(cache) / f"{os.getpid()}.json"
    os.utime(f, (1, 1))
    vb("pre-tool", d, **env)
    assert f.stat().st_mtime == 1  # the same id: not written again
    vb("start", rec("start-clear", r), **env)  # /clear: a new id in the same process
    assert recorded(cache) == {"session": rec("start-clear", r)["session_id"]}
    # rk in Vibe's shell, a child of this runner, finds it (T-397 reads the file)
    if cx.stand.WINDOWS:
        print(f"left out: rk in Vibe's shell finds the record: {NO_PARENTS}")
    else:
        p: subprocess.CompletedProcess[str] = cx.run_rk(
            ["token"], r, VIBE_SESSION="1", CODEX_THREAD_ID="codex-parent", **env)
        assert p.stdout.strip() == rec("start-clear", r)["session_id"][:8], p
    for pid in ("", "x", "../1", "0"):
        other: Path = new_cache()
        vb("pre-tool", d, XDG_CACHE_HOME=str(other), RK_VIBE_PID=pid)
        assert not vibe_dir(other).exists(), pid


def test_start_drops_dead_pids() -> None:
    r: Path = cx.ledger_repo()
    cache: Path = new_cache()
    d: Path = vibe_dir(cache)
    d.mkdir(parents=True)
    gone: subprocess.Popen[bytes] = subprocess.Popen([sys.executable, "-I", "-c", ""])
    gone.wait()
    live: int = os.getppid()
    dead: tuple[int | str, ...] = (gone.pid, "9" * 30)
    for name in (live, *dead):
        (d / f"{name}.json").write_text('{"session": "s"}', encoding="utf-8")
    for name, age in (("count-old", 31), ("count-new", 29)):
        (d / f"{name}.json").write_text('{"count": 1}', encoding="utf-8")
        then: float = time.time() - age * 86400
        os.utime(d / f"{name}.json", (then, then))
    vb("pre-tool", rec("bash", r), XDG_CACHE_HOME=str(cache))
    assert (d / f"{gone.pid}.json").exists()  # only a start looks
    os.utime(d / f"{os.getpid()}.json", (1, 1))  # an old record of a live process
    vb("start", rec("start", r), XDG_CACHE_HOME=str(cache))
    stay: tuple[int | str, ...] = (live, os.getpid(), "count-new")
    if hook_mod.hook.constants.WINDOWS:
        print("left out: the records of dead processes go: the hook cannot ask there")
        stay += dead
    assert sorted(p.name for p in d.iterdir()) == sorted(f"{x}.json" for x in stay)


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


def test_bad_calls_exit_2() -> None:  # K2
    text: str = json.dumps(rec("start", cx.ledger_repo()))
    for args in (["pre-tool"], ["start"], ["prompt"], [], ["pre-tool", "codex"],
                 ["pre-tool", ""], ["pre-tool", "vibe", "x"], ["bogus", "vibe"],
                 ["", "vibe"], ["vibe"], ["vibe", "start"]):
        p: subprocess.CompletedProcess[str] = run(args, text)
        assert (p.returncode, p.stdout) == (2, ""), (args, p)
        assert p.stderr.startswith("usage: rk hook "), (args, p.stderr)
    p = run(["pre-tool", "codex"], text, RK_HARNESS="claude-code")
    assert (p.returncode, p.stdout) == (2, ""), p


def test_texts_name_no_other_tool() -> None:
    with oc.env(RK_HARNESS="vibe", RK_BIN=str(cx.RK_BIN)):
        for text in (*(base._guarded_text(k, "rk") for k in (
                "ledger", "notes", "record")), base._slow_rk(),
                team._team_text("`;` after `rk`"),
                vibe.VIBE_TYPED, vibe.VIBE_BYTES):
            sweep(text)
        buf: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(buf):
            hook_compact._rk_lines(str(cx.TMP / "nowhere" / "rk"))
        sweep(buf.getvalue())
        assert 'start each shell call that uses "rk"' in buf.getvalue()
    sweep(VIBE_VERBS)  # Vibe's own words pass the sweep
    for bad in ("the Write tool", "ask Claude", "opencode asks", "use spawn_agent",
                "a Bash call", "kit 7.7.7"):
        try:
            sweep(bad)
        except AssertionError:
            continue
        raise AssertionError(f"the sweep let through {bad!r}")


def test_launcher_without_rk_refuses_edits_and_shell_lines() -> None:  # D-537
    """The launcher's own refusals (no rk anywhere): an edit and every shell line
    or typed text but a plain read, each with the install line; a plain read and a
    read tool pass; the start notice leads with the install line."""
    r: Path = cx.ledger_repo()
    none: dict[str, str] = {"RK_BIN": "", "HOME": str(cx.TMP / "nohome")}
    head, _, tail = hook_const.INSTALL.partition(" Until then")
    for d in (sh(r, "rm x"), typed(r, "rm x\n"), sh(r, "git worktree remove x"),
              call(r, "file_system.edit", {"file_path": "README.md"})):
        # D-555: the install line, then the way to turn the plugin off, then rk's tail
        reply: str = why(d, launcher=True, **none)
        assert head in reply and reply.endswith(" Until then" + tail), d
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
