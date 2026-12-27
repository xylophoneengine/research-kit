#!/usr/bin/env python3
"""Suite for the session records (DB-265, D-532..D-535). Run: python3 -I
test_sessions.py (PASS/FAIL per test).

The hooks append one line per session and teammate to pm/sessions/records.jsonl (a
folder that ignores itself, D-539) at its start (hook/records.py `note_session`),
named by (harness, sid); every new ledger event carries `harness`; `rk stage-sessions
S-n` joins the two. Hook inputs come from the recorded
fixtures of test_codex_hook.py, test_opencode_hook.py and test_vibe_hook.py (loaded
through test_vibe_hook, with their clean environments); Claude Code has no fixture, so
its inputs are written in its documented shapes."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import IO, Any
from unittest import mock

HERE: Path = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I drops it
import ledger_lines  # noqa: E402


def _load_vibe() -> ModuleType:
    """test_vibe_hook.py as a module (it loads the opencode and Codex suites)."""
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "test_vibe_hook", HERE / "test_vibe_hook.py"
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["test_vibe_hook"] = mod
    spec.loader.exec_module(mod)
    return mod


vt: ModuleType = _load_vibe()
oc: ModuleType = vt.oc
cx: ModuleType = vt.cx
hook_mod: ModuleType = cx.hook_mod
MAIN: str = "01a270a7-0000-4000-8000-00000000c1a0"  # a Claude Code lead's id


def ledger_repo() -> Path:
    """The Codex suite's repo (stage S-1, task T-1), its ledger in weekly files."""
    return cx.ledger_repo()


def by_hand(r: Path, *lines: str) -> None:
    """Adds lines written by hand to the ledger in weekly files."""
    ledger_lines.append(r, *ledger_lines.in_weeks(lines, ledger_lines.read(r)))


def last_event(r: Path) -> dict[str, Any]:
    """The last line of the ledger."""
    return json.loads(ledger_lines.read(r)[-1])


def cache() -> str:
    """A fresh cache folder: the record markers of one test only."""
    return tempfile.mkdtemp(prefix="cache-", dir=cx.TMP)


def store(r: Path) -> Path:
    return r / "pm" / "sessions" / "records.jsonl"


def records(r: Path) -> list[dict[str, Any]]:
    path: Path = store(r)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def run_hook(
    event: str, stdin: dict[str, Any], harness: str, **extra: str
) -> subprocess.CompletedProcess[str]:
    """`rk hook <event>` as cx.hook runs it, the whole result (stderr too)."""
    return subprocess.run(
        [sys.executable, "-I", str(cx.RK), "hook", event], cwd=str(stdin["cwd"]),
        input=json.dumps(stdin), env=cx.base_env(RK_HARNESS=harness, **{
            **cx.INHERITED, **extra,
        }), capture_output=True, text=True, timeout=120, check=False,
    )


def cc_start(r: Path, source: str = "startup") -> dict[str, Any]:
    """Claude Code's SessionStart input (documented shape)."""
    return {
        "session_id": MAIN, "transcript_path": str(cx.TMP / f"{MAIN}.jsonl"),
        "cwd": str(r), "hook_event_name": "SessionStart",
        "permission_mode": "default", "source": source,
    }


def cc_sub(r: Path, stop: bool) -> dict[str, Any]:
    """Claude Code's SubagentStart / SubagentStop input (documented shape): its
    transcript_path is the lead's file, the subagent's own only at the stop."""
    d: dict[str, Any] = {
        "session_id": MAIN, "transcript_path": str(cx.TMP / f"{MAIN}.jsonl"),
        "cwd": str(r), "hook_event_name": "SubagentStop" if stop else "SubagentStart",
        "agent_id": "a1b2c3", "agent_type": "general-purpose",
    }
    if stop:
        own: Path = cx.TMP / MAIN / "subagents" / "agent-a1b2c3.jsonl"
        d.update(agent_transcript_path=str(own), stop_hook_active=False,
                 last_assistant_message="done")
    return d


def cx_sub(r: Path, stop: bool) -> dict[str, Any]:
    """Codex's SubagentStart / SubagentStop input in the shape of the recorded child
    call (recon: session_id the parent, agent_id the child, transcript_path the
    child's rollout at the start, the parent's at the stop)."""
    d: dict[str, Any] = cx.rec("child-bash", r)
    for k in ("tool_name", "tool_input", "tool_use_id"):
        d.pop(k)
    rollout: str = str(cx.TMP / f"rollout-{d['agent_id']}.jsonl")
    d["hook_event_name"] = "SubagentStop" if stop else "SubagentStart"
    d["transcript_path"] = str(cx.TMP / "transcript.jsonl") if stop else rollout
    if stop:
        d.update(agent_transcript_path=rollout, stop_hook_active=False)
    return d


# ---- hook: one record per harness ------------------------------------------------


def test_claude_code_lead_and_subagent() -> None:
    r: Path = ledger_repo()
    env: dict[str, str] = {"XDG_CACHE_HOME": cache(), "CLAUDE_PROJECT_DIR": str(r)}
    cx.hook("start", cc_start(r), "claude-code", **env)
    cx.hook("start", cc_start(r, "resume"), "claude-code", **env)  # no second line
    assert cx.hook("subagent-start", cc_sub(r, False), "claude-code", **env) == ""
    cx.hook("subagent-start", cc_sub(r, False), "claude-code", **env)  # again: none
    assert cx.hook("subagent-stop", cc_sub(r, True), "claude-code", **env) == ""
    cx.hook("subagent-stop", cc_sub(r, True), "claude-code", **env)  # again: none
    got: list[dict[str, Any]] = records(r)
    # DB-274: the start already names the file the stop reports: no second line
    assert [(x["role"], x["sid"]) for x in got] == [
        ("lead", MAIN), ("teammate", "a1b2c3")], got
    lead, start = got
    assert list(lead) == [
        "t", "sid", "harness", "role", "parent", "agent_id", "name", "agent_type",
        "transcript", "export", "cwd"], lead
    assert (lead["harness"], lead["parent"], lead["transcript"], lead["export"]) == (
        "claude-code", None, str(cx.TMP / f"{MAIN}.jsonl"), None), lead
    assert lead["cwd"] == str(r), lead
    # the input's transcript_path is the lead's; the child's file is derived from it
    assert (start["parent"], start["agent_type"], start["name"]) == (
        MAIN, "general-purpose", None), start
    assert start["transcript"] == cc_sub(r, True)["agent_transcript_path"], start


def test_start_of_a_pane_teammate_is_recorded_as_one() -> None:  # D-804
    r: Path = ledger_repo()
    lead: str = "0f5c1a2b-1111-2222-3333-444455556666"
    mate: str = "9a9a9a9a-1111-2222-3333-444455556666"
    flags: list[str] = [  # the flags of a pane teammate's Claude Code process
        "--agent-id", "sr1@session-0f5c1a2b", "--agent-name", "sr1",
        "--team-name", "session-0f5c1a2b",
    ]
    for sid, more, parent in (
        (mate, ["--parent-session-id", lead], lead), (mate[::-1], [], None),
    ):
        fake: subprocess.Popen[bytes] = subprocess.Popen(
            [sys.executable, "-I", "-c", "import time; time.sleep(60)", *flags, *more])
        try:
            data: dict[str, Any] = {**cc_start(r), "session_id": sid}
            run_hook(
                "start", data, "claude-code", XDG_CACHE_HOME=cache(),
                CLAUDE_PID=str(fake.pid), CLAUDE_CODE_SESSION_ID=sid,
                CLAUDE_PROJECT_DIR=str(r),
            )
        finally:
            fake.kill()
            fake.wait()
        got: dict[str, Any] = records(r)[-1]
        assert [got.get(k) for k in (
            "sid", "role", "name", "agent_id", "team", "parent")
                ] == [sid, "teammate", "sr1", sid, "session-0f5c1a2b", parent], got
    home: Path = Path(tempfile.mkdtemp(prefix="home-", dir=cx.TMP))
    mine: Path = cx.TMP / f"{lead}.jsonl"
    kid: Path = cx.TMP / f"{mate}.jsonl"
    own: Path = kid.with_suffix("") / "subagents" / "agent-a7.jsonl"
    own.parent.mkdir(parents=True)
    for f in (mine, kid, own):
        f.write_text("{}\n", encoding="utf-8")
    store(r).write_text("".join(json.dumps(x) + "\n" for x in [
        record("lead", lead, mine),
        record("teammate", mate, kid, parent=lead, agent_id=mate, name="sr1"),
    ]), encoding="utf-8")
    by_hand(r, ev(1, "S-1", "claim", {"session": lead}, sid=lead))
    assert listed(r, home)[2:] == [  # from the records, its helper below it
        f"  claude-code  teammate  sr1  {kid}  exists yes  0.0 MB",
        f"    claude-code  teammate  a7  {own}  exists yes  0.0 MB",
    ]


def test_records_never_show_in_git_status() -> None:  # D-539
    r: Path = ledger_repo()  # a git repo whose .gitignore (none) names nothing
    env: dict[str, str] = {"XDG_CACHE_HOME": cache()}

    def status() -> str:
        return subprocess.run(
            ["git", "-C", str(r), "status", "--porcelain", "--untracked-files=all"],
            check=True, capture_output=True, text=True).stdout

    assert not (r / ".gitignore").exists()
    cx.hook("start", cx.rec("start", r), **env)
    ignore: Path = store(r).parent / ".gitignore"
    assert records(r) and ignore.read_text(encoding="utf-8") == "*\n"
    out: str = status()
    assert "pm/ledger.jsonl" in out and "pm/sessions" not in out, out
    ignore.rename(store(r).parent / "moved")  # gone: the next record writes it again
    assert "pm/sessions" in status()
    cx.hook("subagent-start", cx_sub(r, False), **env)
    assert len(records(r)) == 2 and ignore.is_file()
    assert "pm/sessions" not in status(), status()
    wt: Path = r.parent / f"{r.name}-wt"  # a worktree's records stand in the main one
    for args in (["add", "."],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "-qm", "one"],
                 ["worktree", "add", "-q", "-b", "wt", str(wt)]):
        subprocess.run(["git", "-C", str(r), *args], check=True, capture_output=True)
    cx.hook("start", cx.rec("start", wt), XDG_CACHE_HOME=cache())  # nothing noted yet
    assert not (wt / "pm" / "sessions").exists()


NOT_WRITTEN: str = "[research-kit] session record not written"


def test_failed_write_does_not_fail_the_hook() -> None:
    r: Path = ledger_repo()
    store(r).mkdir(parents=True)  # no file can be appended there
    env: dict[str, str] = {"XDG_CACHE_HOME": cache()}
    p: subprocess.CompletedProcess[str] = run_hook(
        "start", cx.rec("start", r), "codex", **env)
    assert p.returncode == 0, p
    assert NOT_WRITTEN in p.stderr, p.stderr
    assert p.stdout.strip(), "the start block is still printed"
    # crit1 M7: the teammate paths too; a child's guard still decides. DB-267: a
    # teammate prints once; its later calls end at its marker, silent
    for event, stop in (("subagent-start", False), ("subagent-stop", True)):
        p = run_hook(event, cx_sub(r, stop), "codex", **env)
        assert (p.returncode, p.stdout) == (0, ""), p
        assert (NOT_WRITTEN in p.stderr) == (not stop), (event, p.stderr)
    p = run_hook("subagent-stop", cx_sub(r, True), "codex", XDG_CACHE_HOME=cache())
    assert (p.returncode, p.stdout) == (0, "") and NOT_WRITTEN in p.stderr, p
    for n in range(2):
        p = run_hook("pre-tool", oc.oc_tool(
            r, "shell", {"command": "rm f"}, child=True), "opencode", **env)
        assert p.returncode == 0 and (NOT_WRITTEN in p.stderr) == (n == 0), p
        assert '"permissionDecision": "deny"' in p.stdout, p.stdout
        v: subprocess.CompletedProcess[str] = vt.run(
            ["pre-tool", "vibe"], json.dumps(vt.sh(r, "rm f", child=True)), **env)
        assert v.returncode == 0 and (NOT_WRITTEN in v.stderr) == (n == 0), v
        assert json.loads(v.stdout)["decision"] == "deny", v.stdout


# ---- ledger: the harness of each new event -----------------------------------------


# ---- reader: rk stage-sessions -------------------------------------------------------


def ev(n: int, eid: str, kind: str, f: dict[str, Any], **top: str) -> str:
    return json.dumps({
        "ts": f"2026-01-06T10:{n:02d}:00+00:00", "who": "lead", "ev": kind,
        "id": eid, "f": f, "kit": "0.3.5", **top,
    })


def test_stage_sessions_joins_ledger_and_records() -> None:
    r: Path = ledger_repo()
    big: Path = cx.TMP / "big.jsonl"
    with big.open("wb") as fh:  # sparse: over 100 MB on paper, no disk used
        fh.truncate(100_000_001)
    small: Path = cx.TMP / "agent-a1.jsonl"
    small.write_text("{}\n", encoding="utf-8")
    task: dict[str, Any] = {
        "type": "task", "title": "t", "status": "open", "owner": "lead",
        "stage": "S-1", "note": "", "desc": "d", "links": [], "refs": [],
    }
    other: dict[str, Any] = {**task, "type": "stage", "title": "02-software-other",
                             "stage": ""}
    rows: list[str] = [
        ev(1, "S-1", "claim", {"session": "sid-a"}, sid="sid-a", harness="claude-code"),
        ev(2, "S-1", "set", {"note": "x"}, sid="sid-a"),  # old: matched on sid alone
        ev(3, "T-2", "add", task, sid="sid-b"),  # f.stage S-1, no record
        ev(4, "S-1", "claim", {"session": ""}, sid="sid-a", harness="claude-code"),
        ev(5, "S-1", "claim", {"session": "sid-c"}, sid="sid-c"),  # two harnesses
        ev(6, "S-2", "add", other, sid="sid-z", harness="codex"),  # another stage
        # crit1 M8: a set of the stage's task T-1 (no f.stage) counts
        ev(7, "T-1", "set", {"note": "y"}, sid="sid-d"),
        # crit1 M2: a teammate's own id writes: listed under its lead, not as a lead
        ev(8, "T-1", "set", {"note": "z"}, sid="a1", harness="claude-code"),
        ev(9, "T-1", "set", {"note": "w"}, sid="b2", harness="codex"),  # lead not here
        # DB-270 N1: a worker c3 of sid-a and its own worker g4 both write: c3 under
        # sid-a, g4 on its own row (not dropped as if listed under c3)
        ev(10, "T-1", "set", {"note": "v"}, sid="c3", harness="claude-code"),
        ev(11, "T-1", "set", {"note": "u"}, sid="g4", harness="claude-code"),
    ]
    by_hand(r, *rows)
    lead: dict[str, Any] = {
        "t": "x", "sid": "sid-a", "harness": "claude-code", "role": "lead",
        "parent": None, "agent_id": None, "name": None, "agent_type": None,
        "transcript": str(big), "export": None, "cwd": str(r),
    }
    mate: dict[str, Any] = {
        **lead, "sid": "a1", "role": "teammate", "parent": "sid-a", "agent_id": "a1",
        "agent_type": "general-purpose", "transcript": None,
    }
    recs: list[dict[str, Any]] = [
        lead, mate, {**mate, "transcript": str(small)},  # start, then stop
        {**lead, "sid": "sid-c", "harness": "codex",
         "transcript": "/nowhere/x.jsonl"},
        {**lead, "sid": "sid-c", "harness": "opencode", "transcript": None,
         "export": "opencode session export sid-c"},
        {**lead, "sid": "sid-z", "harness": "codex"},
        {**mate, "sid": "b2", "agent_id": "b2", "parent": "sid-q", "harness": "codex"},
        {**mate, "sid": "c3", "agent_id": "c3"},
        {**mate, "sid": "g4", "agent_id": "g4", "parent": "c3"},
    ]
    own: Path = cx.TMP / "own-calls" / "subagents"  # a recap: no helper
    (own / "model-calls").mkdir(parents=True)
    (own / "model-calls" / "calls.jsonl.record").write_text(json.dumps({
        "timestamp": "2026-01-06T11:00:00Z", "attachment": {"source": "recap"}}))
    recs.append({
        **mate, "sid": "h1", "agent_id": "h1", "t": "2026-01-06T11:00:00+00:00",
        "transcript": str(own / "agent-h1.jsonl")})
    store(r).parent.mkdir()
    store(r).write_text(
        "".join(json.dumps(x) + "\n" for x in recs) + "not json\n", encoding="utf-8")
    p: subprocess.CompletedProcess[str] = cx.run_rk(["stage-sessions", "S-1"], r)
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert p.stdout.splitlines() == [
        # DB-270 N3: b2's row (its lead sid-q is not of S-1) is not counted
        "S-1: 4 sessions (its claims and events); records: pm/sessions/records.jsonl",
        f"claude-code  lead  sid-a  {big}  exists yes  100.0 MB  OVER 100 MB",
        f"  claude-code  teammate  a1  {small}  exists yes  0.0 MB",
        "  claude-code  teammate  c3  no transcript recorded",
        "-  lead  sid-b  no record",
        "note: sid-c has records of codex, opencode: check which ran it",
        "codex  lead  sid-c  /nowhere/x.jsonl  exists no",
        "opencode  lead  sid-c  export: opencode session export sid-c",
        "-  lead  sid-d  no record",
        "codex  teammate  b2  no transcript recorded",
        "claude-code  teammate  g4  no transcript recorded",
    ], p.stdout
    before: dict[str, bytes] = ledger_lines.files(r)
    assert cx.run_rk(["stage-sessions", "01-software-demo"], r).stdout == p.stdout
    assert ledger_lines.files(r) == before  # read-only
    bad: subprocess.CompletedProcess[str] = cx.run_rk(["stage-sessions", "T-1"], r)
    assert bad.returncode == 1 and "not a stage" in bad.stdout, bad


# ---- reader: teammates in a pane, a lead without a record (DB-298) -------------------

MATE: str = "02b381b8-0000-4000-8000-0000000000"  # + two digits: a pane teammate's id


def chats(r: Path, home: Path, below: str = "") -> Path:
    """Claude Code's folder for the chats of sessions started in `r` / `below`."""
    name: str = re.sub(r"[^A-Za-z0-9]", "-", str(r.resolve() / below))
    folder: Path = home / ".claude" / "projects" / name
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def chat(
    folder: Path, sid: str, name: str = "", team: str = f"session-{MAIN[:8]}",
    line: int = 7, start: str = "2026-01-06T10:00:00.000Z",
) -> Path:
    """A made-up chat file of 45 lines; with `name` its line `line` names the team and
    the teammate, as Claude Code writes them (line 6 to 8 in real files)."""
    rows: list[dict[str, Any]] = [{"type": "mode", "sessionId": sid}] + [
        {"type": "attachment", "sessionId": sid, "timestamp": start}
        for _ in range(44)
    ]
    if name:
        rows[line - 1].update(teamName=team, agentName=name)
    path: Path = folder / f"{sid}.jsonl"
    path.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf-8")
    return path


def stage_repo(
    recs: list[dict[str, Any]], *sessions: tuple[str, str]
) -> tuple[Path, Path]:
    """(repo, empty home): stage S-1 claimed by each (harness, sid) of `sessions`, and
    `recs` as the records."""
    r: Path = ledger_repo()
    claims: list[str] = []
    for n, (tool, sid) in enumerate(sessions, 1):
        top: dict[str, str] = {"harness": tool} if tool else {}
        claims.append(ev(n, "S-1", "claim", {"session": sid}, sid=sid, **top))
    by_hand(r, *claims)
    if recs:
        store(r).parent.mkdir()
        store(r).write_text(
            "".join(json.dumps(x) + "\n" for x in recs), encoding="utf-8")
    return r, Path(tempfile.mkdtemp(prefix="home-", dir=cx.TMP))


def record(
    role: str, sid: str, transcript: Path | None, **more: object
) -> dict[str, Any]:
    """A line of records.jsonl as Claude Code's hooks write it."""
    return {
        "t": "2026-01-06T11:00:00+00:00", "sid": sid, "harness": "claude-code",
        "role": role, "parent": None, "agent_id": None, "name": None,
        "agent_type": None, "transcript": str(transcript) if transcript else None,
        "export": None, "cwd": "/nowhere", **more,
    }


def listed(r: Path, home: Path, **extra: str) -> list[str]:
    """The lines of rk stage-sessions S-1 under `home`; it writes nothing there."""
    before: list[Path] = sorted(home.rglob("*"))
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["stage-sessions", "S-1"], r, HOME=str(home), **extra)
    assert (p.returncode, p.stderr) == (0, ""), (p.stdout, p.stderr)
    assert sorted(home.rglob("*")) == before
    return p.stdout.splitlines()


def test_pane_teammate_is_listed() -> None:
    r, home = stage_repo([], *(
        ("claude-code", s) for s in (MAIN, MATE + "02", "a2")))
    dev: Path = chats(r, home, "pm/worktrees/dev")  # the lead works in a worktree
    lead: Path = chat(dev, MAIN)
    kid: Path = dev / MAIN / "subagents" / "agent-a1.jsonl"
    kid.parent.mkdir(parents=True)
    kid.write_text("{}\n", encoding="utf-8")
    store(r).parent.mkdir()
    store(r).write_text("".join(json.dumps(x) + "\n" for x in [
        record("lead", MAIN, lead),
        # its own start wrote a record that calls it a lead, and it wrote to the ledger
        record("lead", MATE + "02", dev / f"{MATE}02.jsonl"),
        record("teammate", "a1", kid, parent=MAIN, agent_id="a1", name="sub1"),
        # that teammate's own helper, which wrote too: still listed, below it
        record("teammate", "a2", kid, parent=MATE + "02", agent_id="a2"),
    ]), encoding="utf-8")
    one: Path = chat(dev, MATE + "01", "exp1", start="2026-01-06T12:00:00.000Z")
    two: Path = chat(dev, MATE + "02", "crit2", start="2026-01-06T11:00:00.000Z")
    top: Path = chat(chats(r, home), MATE + "03", "sr3", line=40,
                     start="2026-01-06T13:00:00.000Z")
    other: Path = chat(chats(r, home, "pm/worktrees/T-9"), MATE + "04", "jr4",
                       start="2026-01-06T14:00:00.000Z")
    chat(dev, MATE + "05", "late", line=41)  # past the lines that are read
    odd: Path = chat(dev, MATE + "06")  # a chat that only talks about such a line
    odd.write_text(json.dumps({"message": {
        "teamName": f"session-{MAIN[:8]}", "agentName": "quoted"}}) + "\nno json\n[]\n",
        encoding="utf-8")
    (dev / f"{MATE}07.jsonl").mkdir()  # no file
    (dev / f"{MATE}08.jsonl").write_bytes(b"\xff\xfe teamName\n")
    assert listed(r, home) == [
        "S-1: 1 sessions (its claims and events); records: pm/sessions/records.jsonl",
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        f"  claude-code  teammate  sub1  {kid}  exists yes  0.0 MB",
        f"  claude-code  teammate  crit2  {two}  exists yes  0.0 MB",
        f"    claude-code  teammate  a2  {kid}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {one}  exists yes  0.0 MB",
        f"  claude-code  teammate  sr3  {top}  exists yes  0.0 MB",
        f"  claude-code  teammate  jr4  {other}  exists yes  0.0 MB",
    ]


# ---- reader: a lead after a /clear, Workflow agents, a lost lead (T-516) -------------


def starts(lead: Path, *mates: tuple[str, str]) -> None:
    """Append to chat `lead` what Claude Code writes when the lead starts a teammate in
    a pane, for each (agent id `<name>@<team>`, time)."""
    with lead.open("a", encoding="utf-8") as fh:
        for who, at in mates:
            fh.write(json.dumps({"type": "user", "timestamp": at, "toolUseResult": {
                "status": "teammate_spawned", "team_name": who.rpartition("@")[2],
                "agent_id": who}}) + "\n")


def test_teammates_started_after_a_clear() -> None:
    """A /clear gives the lead a new id while its team keeps the old one: the lead's
    chat says whom it started. Each teammate stands under one lead only."""
    old, fork = "0a0a0a0a-0000-4000-8000-000000000001", MATE + "99"
    team: str = f"session-{old[:8]}"
    for leads in ((old, MAIN, fork), (MAIN,)):
        r, home = stage_repo([], *(("claude-code", s) for s in leads))
        dev: Path = chats(r, home, "pm/worktrees/dev")
        before: Path = chat(dev, old, start="2026-01-06T09:00:00.000Z")
        after: Path = chat(dev, MAIN, start="2026-01-06T12:00:00.000Z")
        copy: Path = chat(dev, fork, start="2026-01-06T12:00:00.000Z")
        starts(before, (f"exp1@{team}", "2026-01-06T09:10:00.000Z"))
        with after.open("a", encoding="utf-8") as fh:  # talk of a start, broken lines
            fh.write(json.dumps({"message": {
                "team_name": team, "agent_id": f"exp4@{team}"}}) + "\n")
            fh.write('{"team_name"\n["team_name"]\n{"toolUseResult": ["team_name"]}\n'
                     '{"toolUseResult": {"team_name": 5, "agent_id": null}}\n')
        starts(after, (f"exp1@{team}", "2026-01-06T13:00:00.000Z"),  # the name again
               (f"exp2@{team}", "noon"))
        starts(copy, (f"exp1@{team}", "2026-01-06T13:00:00.000Z"))  # a forked session
        chat(dev, MATE + "09", "exp2", team="session-99999999",  # another lead's exp2
             start="2026-01-06T13:05:00.000Z")
        mates: list[Path] = [
            chat(dev, f"{MATE}0{n}", name, team=of, start=f"2026-01-06T{at}.000Z")
            for n, (name, of, at) in enumerate((
                ("exp1", team, "09:10:02"), ("exp4", team, "09:20:00"),
                ("exp1", team, "13:00:02"), ("exp2", team, "13:05:00"),
                ("exp3", f"session-{MAIN[:8]}", "13:10:00"),
            ))
        ]
        rows: list[str] = [
            f"  claude-code  teammate  {name}  {m}  exists yes  0.0 MB"
            for name, m in zip(("exp1", "exp4", "exp1", "exp2", "exp3"), mates)
        ]
        want: list[str] = [
            f"claude-code  lead  {MAIN}  {after}  exists yes  0.0 MB", *rows[2:]]
        if old in leads:  # exp4 stands in no lead's chat: by the id in its team's name
            want = [f"claude-code  lead  {old}  {before}  exists yes  0.0 MB",
                    *rows[:2], *want,
                    f"claude-code  lead  {fork}  {copy}  exists yes  0.0 MB"]
        assert listed(r, home)[1:] == want, leads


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
