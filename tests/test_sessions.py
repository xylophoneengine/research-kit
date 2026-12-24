#!/usr/bin/env python3
"""Suite for the session records (DB-265, D-532..D-535). Run: python3 -I
test_sessions.py (PASS/FAIL per test).

The hooks append one line per session and teammate to pm/sessions/records.jsonl (a
folder that ignores itself, D-539) at its start (hook/records.py `_note_session`),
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
hook_records: ModuleType = importlib.import_module("research_kit.scripts.hook.records")
MAIN: str = "01a270a7-0000-4000-8000-00000000c1a0"  # a Claude Code lead's id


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
    r: Path = cx.ledger_repo()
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


def test_claude_code_child_start_names_its_file() -> None:  # DB-274, DB-275
    """A start writes <lead file without .jsonl>/subagents/agent-<id>.jsonl; the stop
    with the same file adds nothing; an id `a<type>-<hex>` gives the name; a lead file
    without .jsonl gives no path; Codex keeps its own rule."""
    r: Path = cx.ledger_repo()
    home: str = "/nowhere/.claude/projects/-w-repo/"
    lead_file: str = home + MAIN + ".jsonl"
    own: str = str(Path(home + MAIN) / "subagents" / "agent-at1-ab12.jsonl")
    start: dict[str, Any] = {
        **cc_sub(r, False), "transcript_path": lead_file, "agent_id": "at1-ab12",
        "agent_type": "t1",
    }
    stop: dict[str, Any] = {
        **start, "hook_event_name": "SubagentStop", "agent_transcript_path": own,
    }
    with oc.env(RK_HARNESS="claude-code", XDG_CACHE_HOME=cache()):
        rec: dict[str, Any] = hook_records._session_record(start, teammate=True)
        assert (rec["transcript"], rec["name"], rec["agent_type"]) == (
            own, "t1", "t1"), rec
        assert hook_records._session_record(stop, teammate=True)["transcript"] == own
        odd: dict[str, Any] = {**start, "agent_id": "ax-1", "agent_type": "t1"}
        assert hook_records._session_record(odd, teammate=True)["name"] is None
        plain: dict[str, Any] = {**start, "agent_id": "a3c699a64e39d779b",
                                 "agent_type": "general-purpose"}
        assert hook_records._session_record(plain, teammate=True)["name"] is None
        bare: dict[str, Any] = {**start, "transcript_path": "/nowhere/lead"}
        assert hook_records._session_record(bare, teammate=True)["transcript"] is None
        both: dict[str, Any] = {**start, "agent_name": "pat"}
        assert hook_records._session_record(both, teammate=True)["name"] == "pat"
        hook_records._note_session(start, teammate=True)
        hook_records._note_session(stop, teammate=True)
    got: list[dict[str, Any]] = records(r)
    assert [(x["sid"], x["name"], x["transcript"]) for x in got] == [
        ("at1-ab12", "t1", own)], got
    with oc.env(RK_HARNESS="codex"):  # not Claude Code: no derived path, no name
        cod: dict[str, Any] = {**start, "transcript_path": "/nowhere/rollout.jsonl"}
        rec = hook_records._session_record({**cod, "agent_type": "t1"}, teammate=True)
        assert (rec["name"], rec["transcript"]) == (
            None, "/nowhere/rollout.jsonl"), rec
        rec = hook_records._session_record(
            {**stop, "agent_transcript_path": ""}, teammate=True)
        assert rec["transcript"] is None and rec["name"] is None, rec


def test_claude_code_helper_stop_writes_nothing() -> None:  # DB-273
    """prompt_suggestion's SubagentStop (agent_id set, agent_type empty, no start
    before) leaves no record and no marker; a child with a start keeps its stop; the
    same stop under Codex is still recorded."""
    r: Path = cx.ledger_repo()
    helper: dict[str, Any] = {
        **cc_sub(r, True), "agent_id": "a51619641526fb3bd", "agent_type": "",
        "agent_transcript_path": "",
    }
    err: io.StringIO = io.StringIO()
    with oc.env(RK_HARNESS="claude-code", XDG_CACHE_HOME=cache()), \
            contextlib.redirect_stderr(err):
        hook_records._note_session(helper, teammate=True)
        hook_records._note_session(helper, teammate=True)
        assert records(r) == [] and err.getvalue() == "", err.getvalue()
        start: dict[str, Any] = {**helper, "hook_event_name": "SubagentStart"}
        hook_records._note_session(start, teammate=True)  # a typeless child's start
        hook_records._note_session({**helper, "agent_transcript_path": str(
            cx.TMP / "x" / "subagents" / "agent-a51619641526fb3bd.jsonl")},
            teammate=True)
    assert [x["sid"] for x in records(r)] == ["a51619641526fb3bd"] * 2, records(r)
    c: Path = cx.ledger_repo()
    with oc.env(RK_HARNESS="codex", XDG_CACHE_HOME=cache()):
        hook_records._note_session({**helper, "cwd": str(c)}, teammate=True)
    assert len(records(c)) == 1, records(c)


def test_codex_lead_and_child() -> None:
    r: Path = cx.ledger_repo()
    env: dict[str, str] = {"XDG_CACHE_HOME": cache()}
    cx.hook("start", cx.rec("start", r), **env)
    again: dict[str, Any] = {**cx.rec("start", r), "source": "resume"}
    cx.hook("start", again, **env)  # crit1 M7: a resume writes no second line
    assert cx.hook("subagent-start", cx_sub(r, False), **env) == ""
    assert cx.hook("subagent-stop", cx_sub(r, True), **env) == ""  # same rollout
    got: list[dict[str, Any]] = records(r)
    assert [(x["harness"], x["role"]) for x in got] == [
        ("codex", "lead"), ("codex", "teammate")], got
    lead, child = got
    assert (lead["sid"], lead["transcript"]) == (
        cx.rec("start", r)["session_id"], str(cx.TMP / "transcript.jsonl")), lead
    sub: dict[str, Any] = cx_sub(r, False)
    assert (child["sid"], child["agent_id"], child["parent"], child["transcript"]) == (
        sub["agent_id"], sub["agent_id"], sub["session_id"], sub["transcript_path"]
    ), child


def test_opencode_lead_and_child() -> None:
    r: Path = cx.ledger_repo()
    env: dict[str, str] = {"XDG_CACHE_HOME": cache()}
    oc.oc("start", oc.rec("start", r), **env)
    oc.oc("start", oc.rec("start", r), **env)  # after a compaction: no second line
    for _ in range(2):  # the second call of the child: its marker, no line
        oc.oc("pre-tool", oc.rec("child-shell", r), **env)
    got: list[dict[str, Any]] = records(r)
    assert [(x["harness"], x["role"]) for x in got] == [
        ("opencode", "lead"), ("opencode", "teammate")], got
    lead, child = got
    sid: str = oc.rec("start", r)["session_id"]
    kid: dict[str, Any] = oc.rec("child-shell", r)
    assert (lead["sid"], lead["transcript"], lead["export"]) == (
        sid, None, f"opencode session export {sid}"), lead
    assert (child["sid"], child["parent"], child["agent_type"], child["export"]) == (
        kid["agent_id"], kid["parent_session_id"], "spike-child",
        f"opencode session export {kid['agent_id']}"), child


def test_vibe_lead_and_child() -> None:
    r: Path = cx.ledger_repo()
    store: Path = cx.TMP / "vibe-store"
    env: dict[str, str] = {"XDG_CACHE_HOME": cache()}
    vt.vb("start", vt.rec("start", r, store), **env)
    vt.vb("start", vt.rec("start", r, store), **env)  # same folder: no second line
    child: Path = cx.TMP / "vibe-child-store"
    for _ in range(2):
        vt.vb("pre-tool", vt.rec("child-bash", r, child), **env)
    got: list[dict[str, Any]] = records(r)
    assert [(x["harness"], x["role"]) for x in got] == [
        ("vibe", "lead"), ("vibe", "teammate")], got
    lead, mate = got
    start: dict[str, Any] = vt.rec("start", r, store)
    kid: dict[str, Any] = vt.rec("child-bash", r, child)
    assert (lead["sid"], lead["transcript"], lead["name"]) == (
        start["session_id"], str(store), "default"), lead
    assert (mate["sid"], mate["parent"], mate["transcript"]) == (
        kid["session_id"], kid["parent_session_id"], str(child)), mate


def test_records_never_show_in_git_status() -> None:  # D-539
    r: Path = cx.ledger_repo()  # a git repo whose .gitignore (none) names nothing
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


def test_no_ledger_no_record() -> None:
    d: Path = Path(tempfile.mkdtemp(prefix="plain-", dir=cx.TMP))
    cx.hook("start", cx.rec("start", d), XDG_CACHE_HOME=cache())
    assert not (d / "pm").exists()


NOT_WRITTEN: str = "[research-kit] session record not written"


def test_failed_write_does_not_fail_the_hook() -> None:
    r: Path = cx.ledger_repo()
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


def test_unrecordable_child_looks_and_prints_once() -> None:  # DB-267
    """A child with no ledger or a failing write looks for the repo on its first call
    only; a later call, a stop with a transcript too, ends at its marker. A lead
    without a ledger looks again at its next start."""
    plain: Path = Path(tempfile.mkdtemp(prefix="plain-", dir=cx.TMP))
    bad: Path = cx.ledger_repo()
    store(bad).mkdir(parents=True)  # no file can be appended there
    walk: Callable[[str], str] = hook_mod.hook.base._kit_root
    walks: list[str] = []

    def count(root: str) -> str:
        walks.append(root)
        return walk(root)

    hook_mod.hook.base._kit_root = count
    try:
        for where, lines in ((plain, 0), (bad, 1)):
            kid: dict[str, Any] = oc.rec("child-shell", where)
            stop: dict[str, Any] = {**kid, "agent_transcript_path": str(cx.TMP / "k")}
            err: io.StringIO = io.StringIO()
            walks.clear()
            with oc.env(RK_HARNESS="opencode", XDG_CACHE_HOME=cache()), \
                    contextlib.redirect_stderr(err):
                for _ in range(3):
                    hook_records._note_session(kid, teammate=True, once=True)
                hook_records._note_session(stop, teammate=True)
            assert len(walks) == 1, (where, walks)
            assert err.getvalue().count(NOT_WRITTEN) == lines, err.getvalue()
            assert err.getvalue().count("\n") == lines, err.getvalue()
        walks.clear()
        with oc.env(RK_HARNESS="opencode", XDG_CACHE_HOME=cache()):
            for _ in range(2):
                hook_records._note_session(oc.rec("start", plain), teammate=False)
        assert len(walks) == 2, walks
    finally:
        hook_mod.hook.base._kit_root = walk
    assert records(bad) == [] and not (plain / "pm").exists()


def test_odd_id_is_reported() -> None:  # crit1 M6 (a)
    r: Path = cx.ledger_repo()
    odd: dict[str, Any] = {**cx_sub(r, False), "agent_id": "a.b@c"}
    p: subprocess.CompletedProcess[str] = run_hook(
        "subagent-start", odd, "codex", XDG_CACHE_HOME=cache())
    assert p.returncode == 0 and NOT_WRITTEN in p.stderr, p
    assert "'a.b@c'" in p.stderr and records(r) == [], p.stderr


def test_codex_stop_never_takes_the_parent_file() -> None:  # crit1 M6 (b)
    r: Path = cx.ledger_repo()
    stop: dict[str, Any] = cx_sub(r, True)
    del stop["agent_transcript_path"]  # its transcript_path is the parent's
    with oc.env(RK_HARNESS="codex"):
        assert hook_records._session_record(stop, teammate=True)["transcript"] is None
        start: dict[str, Any] = cx_sub(r, False)
        assert hook_records._session_record(start, teammate=True)[
            "transcript"
        ] == start["transcript_path"]


def test_worktree_with_its_own_pm_writes_the_main_records() -> None:  # crit1 B1
    main: Path = cx.ledger_repo()
    wt: Path = main.parent / f"{main.name}-wt"
    for args in (
        ["add", "."],
        ["-c", "user.name=pat", "-c", "user.email=pat@example.invalid",
         "-c", "commit.gpgsign=false", "commit", "-qm", "one"],
        ["worktree", "add", "-q", "-b", "wt", str(wt)],
    ):
        subprocess.run(
            ["git", "-C", str(main), *args], check=True, capture_output=True)
    assert (wt / "pm" / "ledger.jsonl").is_file()  # pm/ in git: the worktree has one
    start: dict[str, Any] = cx.rec("start", wt)
    cx.hook("start", start, XDG_CACHE_HOME=cache())
    assert not (wt / "pm" / "sessions").exists() and store(main).is_file()
    sid: str = start["session_id"]
    with (main / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(ev(1, "S-1", "claim", {"session": sid}, sid=sid, harness="codex")
                 + "\n")
    for where in (main, wt):  # rk reads the main checkout's ledger from either
        out: list[str] = cx.run_rk(["stage-sessions", "S-1"], where).stdout.splitlines()
        assert out[1:] and out[1].startswith(
            f"codex  lead  {sid}  {start['transcript_path']}  exists "), out


def test_known_teammate_costs_one_stat() -> None:
    """A tool call of a recorded child reads its marker and nothing else."""
    r: Path = cx.ledger_repo()
    kid: dict[str, Any] = oc.rec("child-shell", r)
    err: io.StringIO = io.StringIO()
    with oc.env(RK_HARNESS="opencode", XDG_CACHE_HOME=cache()), \
            contextlib.redirect_stderr(err):
        hook_records._note_session(kid, teammate=True, once=True)
        assert len(records(r)) == 1
        walk: Callable[[str], str] = hook_mod.hook.base._kit_root

        def boom(root: str) -> str:
            raise AssertionError("the repo was looked for")

        hook_mod.hook.base._kit_root = boom
        try:
            hook_records._note_session(kid, teammate=True, once=True)
        finally:
            hook_mod.hook.base._kit_root = walk
    assert err.getvalue() == "", err.getvalue()
    assert len(records(r)) == 1


# ---- ledger: the harness of each new event -----------------------------------------


def add_task(r: Path, title: str, **extra: str) -> None:
    p: subprocess.CompletedProcess[str] = cx.run_rk(
        ["add", "task", title, "--stage", "S-1", "--note", "n", "--desc", "d"], r,
        **extra)
    assert p.returncode == 0, (p.stdout, p.stderr)


def test_new_events_carry_harness_old_still_read() -> None:
    r: Path = cx.ledger_repo()  # its rows predate harness (and sid)
    add_task(r, "under codex", RK_HARNESS="codex", CODEX_THREAD_ID="th-1")
    ev: dict[str, Any] = cx.last_event(r)
    assert (ev["harness"], ev["sid"]) == ("codex", "th-1"), ev
    add_task(r, "in a plain shell")
    assert cx.last_event(r)["harness"] == "", cx.last_event(r)
    p: subprocess.CompletedProcess[str] = cx.run_rk(["show", "S-1"], r)
    assert p.returncode == 0 and "history:" in p.stdout, (p.stdout, p.stderr)


# ---- reader: rk stage-sessions -------------------------------------------------------


def ev(n: int, eid: str, kind: str, f: dict[str, Any], **top: str) -> str:
    return json.dumps({
        "ts": f"2026-01-06T10:{n:02d}:00+00:00", "who": "lead", "ev": kind,
        "id": eid, "f": f, "kit": "0.3.5", **top,
    })


def test_stage_sessions_joins_ledger_and_records() -> None:
    r: Path = cx.ledger_repo()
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
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("\n".join(rows) + "\n")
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
    before: bytes = (r / "pm" / "ledger.jsonl").read_bytes()
    assert cx.run_rk(["stage-sessions", "01-software-demo"], r).stdout == p.stdout
    assert (r / "pm" / "ledger.jsonl").read_bytes() == before  # read-only
    bad: subprocess.CompletedProcess[str] = cx.run_rk(["stage-sessions", "T-1"], r)
    assert bad.returncode == 1 and "not a stage" in bad.stdout, bad


def test_stage_sessions_without_store() -> None:
    r: Path = cx.ledger_repo()
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(ev(1, "S-1", "claim", {"session": "s1"}, sid="s1", harness="vibe")
                 + "\n")
    p: subprocess.CompletedProcess[str] = cx.run_rk(["stage-sessions", "S-1"], r)
    assert p.stdout.splitlines()[1:] == ["vibe  lead  s1  no record"], p.stdout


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
    r: Path = cx.ledger_repo()
    with (r / "pm" / "ledger.jsonl").open("a", encoding="utf-8") as fh:
        for n, (tool, sid) in enumerate(sessions, 1):
            top: dict[str, str] = {"harness": tool} if tool else {}
            fh.write(ev(n, "S-1", "claim", {"session": sid}, sid=sid, **top) + "\n")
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


def test_helpers_of_a_pane_teammate_are_listed() -> None:
    mate: str = MATE + "01"  # it never wrote to the ledger; its helper a4 did
    r, home = stage_repo([], ("claude-code", MAIN), ("claude-code", "a4"))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    lead: Path = chat(dev, MAIN)
    one: Path = chat(dev, mate, "exp1")
    two: Path = chat(dev, MATE + "02", "exp2", start="2026-01-06T11:00:00.000Z")
    below: Path = dev / mate / "subagents"
    files: dict[str, Path] = {}
    for n in ("a1", "a2", "a4", "asub-0f"):
        files[n] = below / f"agent-{n}.jsonl"
        files[n].parent.mkdir(parents=True, exist_ok=True)
        files[n].write_text("{}\n", encoding="utf-8")
    (below / "agent-a1.meta.json").write_text("{}\n", encoding="utf-8")  # no chat
    (below / "notes.jsonl").write_text("{}\n", encoding="utf-8")
    store(r).parent.mkdir()
    store(r).write_text("".join(json.dumps(x) + "\n" for x in [
        record("lead", MAIN, lead),
        record("lead", mate, one),
        record("teammate", "a2", None, parent=mate, agent_id="a2", name="sub2"),
        record("teammate", "a3", below / "agent-a3.jsonl", parent=mate, agent_id="a3"),
        record("teammate", "a4", files["a4"], parent=mate, agent_id="a4"),
    ]), encoding="utf-8")
    assert listed(r, home) == [
        "S-1: 1 sessions (its claims and events); records: pm/sessions/records.jsonl",
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {one}  exists yes  0.0 MB",
        # recorded without a path, found by its file; a deleted one; then no record
        f"    claude-code  teammate  sub2  {files['a2']}  exists yes  0.0 MB",
        f"    claude-code  teammate  a3  {below / 'agent-a3.jsonl'}  exists no",
        f"    claude-code  teammate  a4  {files['a4']}  exists yes  0.0 MB",
        f"    claude-code  teammate  a1  {files['a1']}  exists yes  0.0 MB",
        f"    claude-code  teammate  asub-0f  {files['asub-0f']}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp2  {two}  exists yes  0.0 MB",
    ]


def test_pane_teammate_of_another_lead() -> None:
    r, home = stage_repo([], ("claude-code", MAIN))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    lead: Path = chat(dev, MAIN, start="2026-01-06T10:00:00.000Z")
    store(r).parent.mkdir()
    store(r).write_text(json.dumps(record("lead", MAIN, lead)) + "\n", encoding="utf-8")
    chat(dev, MATE + "01", "exp1", team="session-99999999")
    chat(dev, MATE + "02", "exp2", team=f"session-{MAIN[:8]}0")  # compared as a whole
    # its folder's name only begins with the same letters: another project, not opened
    chat(chats(Path(f"{r.resolve()}chen"), home), MATE + "03", "exp3")
    chat(chats(home, home), MATE + "04", "exp4")
    old: Path = chat(dev, MATE + "05", "exp5")  # last changed before the lead began
    os.utime(old, (1_767_600_000, 1_767_600_000))  # 2026-01-05
    assert listed(r, home)[1:] == [
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB"]


def test_lead_without_record_is_found() -> None:
    old: str = "03c492c9-0000-4000-8000-000000000001"  # an event from before `harness`
    r, home = stage_repo(
        [record("teammate", "a1", None, parent=MAIN, agent_id="a1", name="sub1")],
        ("claude-code", MAIN), ("", old), ("codex", "th-1"), ("", "gone"),
    )
    lead: Path = chat(chats(r, home, "pm/worktrees/dev"), MAIN)
    mate: Path = chat(chats(r, home), MATE + "01", "exp1")
    first: Path = chat(chats(r, home), old)
    chat(chats(r, home), "th-1")  # Codex keeps its files elsewhere: not looked for
    want: list[str] = [
        "S-1: 4 sessions (its claims and events); records: pm/sessions/records.jsonl",
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        "  claude-code  teammate  sub1  no transcript recorded",
        f"  claude-code  teammate  exp1  {mate}  exists yes  0.0 MB",
        f"claude-code  lead  {old}  {first}  exists yes  0.0 MB",
        "codex  lead  th-1  no record",
        "-  lead  gone  no record",
    ]
    assert listed(r, home) == want
    empty: Path = Path(tempfile.mkdtemp(prefix="home-", dir=cx.TMP))
    assert listed(r, empty, CLAUDE_CONFIG_DIR=str(home / ".claude")) == want


def test_helpers_of_a_lead_are_listed() -> None:
    old, gone = "03c492c9-0000-4000-8000-000000000001", MATE + "09"
    r, home = stage_repo(
        [], ("claude-code", MAIN), ("", old), ("claude-code", gone))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    files: list[Path] = []
    for sid, n in ((MAIN, "a1"), (MAIN, "aexp1-0f"), (old, "acrit1-1f"), (gone, "a3")):
        files.append(dev / sid / "subagents" / f"agent-{n}.jsonl")
        files[-1].parent.mkdir(parents=True, exist_ok=True)
        files[-1].write_text("{}\n", encoding="utf-8")
    lead, first = chat(dev, MAIN), chat(dev, old)
    mate: Path = chat(dev, MATE + "01", "exp1")
    store(r).parent.mkdir()
    store(r).write_text("".join(json.dumps(x) + "\n" for x in [
        record("lead", MAIN, lead),
        record("teammate", "a1", files[0], parent=MAIN, agent_id="a1", name="sub1"),
        record("lead", gone, dev / f"{gone}.jsonl"),  # its chat was deleted since
    ]), encoding="utf-8")
    assert listed(r, home)[1:] == [
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        f"  claude-code  teammate  sub1  {files[0]}  exists yes  0.0 MB",
        f"  claude-code  teammate  aexp1-0f  {files[1]}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {mate}  exists yes  0.0 MB",
        f"claude-code  lead  {old}  {first}  exists yes  0.0 MB",
        f"  claude-code  teammate  acrit1-1f  {files[2]}  exists yes  0.0 MB",
        f"claude-code  lead  {gone}  {dev / gone}.jsonl  exists no",
        f"  claude-code  teammate  a3  {files[3]}  exists yes  0.0 MB",
    ]


def test_claude_codes_own_calls_are_left_out() -> None:
    """A recap or a compact starts a helper that never has a chat: no lost chat."""
    r, home = stage_repo([], ("claude-code", MAIN))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    lead: Path = chat(dev, MAIN)
    one: Path = chat(dev, MATE + "01", "exp1", start="2026-01-06T10:01:00.000Z")
    two: Path = chat(dev, MATE + "02", "exp2", start="2026-01-06T10:02:00.000Z")

    def call(source: str, at: str) -> bytes:
        return json.dumps({"type": "attachment", "timestamp": at, "attachment": {
            "type": "model_call", "source": source}}).encode() + b"\n"

    recap: bytes = call("recap", "2026-01-06T11:00:00.900Z")
    odd: bytes = (  # lines of another format or broken: skipped, no error
        b'\xff"recap"\nno "recap" json\n["recap"]\n"recap"\n{"recap": 1}\n'
        b'{"attachment": null, "timestamp": "recap"}\n'
        b'{"attachment": {"source": "recap"}}\n'
        b'{"attachment": {"source": "recap"}, "timestamp": 5}\n'
        b'{"attachment": {"source": "recap"}, "timestamp": "noon"}\n'
    )
    for sid, lines in (
        (MAIN, recap),
        (MATE + "01", odd + recap + call("WebFetch", "2026-01-06T12:00:01.000Z")
         + call("compact", "2026-01-06T13:00:00.200Z")),
    ):
        log: Path = dev / sid / "subagents" / "model-calls" / "calls.jsonl.record"
        log.parent.mkdir(parents=True)
        log.write_bytes(lines)

    def helper(n: str, parent: str, at: str) -> dict[str, Any]:
        path: Path = dev / parent / "subagents" / f"agent-{n}.jsonl"
        return record("teammate", n, path, parent=parent, agent_id=n, t=at)

    recs: list[dict[str, Any]] = [
        record("lead", MAIN, lead),
        helper("a0", MAIN, "2026-01-06T11:00:00+00:00"),  # the lead's own recap
        helper("a1", MATE + "01", "2026-01-06T12:00:00+01:00"),  # a recap
        helper("a2", MATE + "01", "2026-01-06T12:00:00+00:00"),  # by a web call
        helper("a3", MATE + "01", "2026-01-06T11:00:07+00:00"),  # 6 s after it
        helper("a4", MATE + "01", "2026-01-06T11:00:01+00:00"),  # has a chat
        helper("a5", MATE + "01", "some day"),
        helper("a6", MATE + "02", "2026-01-06T11:00:00+00:00"),  # no model-calls/
        helper("a7", MATE + "01", "2026-01-06T13:00:00+00:00"),  # a compact
    ]
    Path(recs[5]["transcript"]).write_text("{}\n", encoding="utf-8")
    store(r).parent.mkdir()
    store(r).write_text("".join(json.dumps(x) + "\n" for x in recs), encoding="utf-8")
    below: str = str(dev / f"{MATE}01" / "subagents") + os.sep
    assert listed(r, home)[1:] == [
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {one}  exists yes  0.0 MB",
        f"    claude-code  teammate  a2  {below}agent-a2.jsonl  exists no",
        f"    claude-code  teammate  a3  {below}agent-a3.jsonl  exists no",
        f"    claude-code  teammate  a4  {below}agent-a4.jsonl  exists yes  0.0 MB",
        f"    claude-code  teammate  a5  {below}agent-a5.jsonl  exists no",
        f"  claude-code  teammate  exp2  {two}  exists yes  0.0 MB",
        f"    claude-code  teammate  a6  {recs[7]['transcript']}  exists no",
    ]


def test_missing_transcript_is_said() -> None:
    r, home = stage_repo([], ("claude-code", MAIN), ("claude-code", "gone"))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    lead: Path = dev / f"{MAIN}.jsonl"  # recorded, deleted since
    kid: Path = dev / MAIN / "subagents" / "agent-a1.jsonl"
    store(r).parent.mkdir()
    store(r).write_text("".join(json.dumps(x) + "\n" for x in [
        record("lead", MAIN, lead),
        record("teammate", "a1", kid, parent=MAIN, agent_id="a1", name="sub1"),
    ]), encoding="utf-8")
    mate: Path = chat(dev, MATE + "01", "exp1")
    assert listed(r, home)[1:] == [
        f"claude-code  lead  {MAIN}  {lead}  exists no",
        f"  claude-code  teammate  sub1  {kid}  exists no",
        f"  claude-code  teammate  exp1  {mate}  exists yes  0.0 MB",
        "claude-code  lead  gone  no record",
    ]
    empty: Path = Path(tempfile.mkdtemp(prefix="home-", dir=cx.TMP))  # no .claude
    assert listed(r, empty)[-1] == "claude-code  lead  gone  no record"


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


def test_workflow_agents_are_listed() -> None:
    r, home = stage_repo([], ("claude-code", MAIN))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    lead, mate = chat(dev, MAIN), chat(dev, MATE + "01", "exp1")
    files: list[Path] = []
    for sid, below in ((MAIN, "agent-a1"), (MAIN, "workflows/wf_1-2/agent-w1"),
                       (MAIN, "workflows/wf_3-4/agent-w2"),
                       (MATE + "01", "workflows/wf_5-6/agent-w3")):
        files.append(dev / sid / "subagents" / f"{below}.jsonl")
        files[-1].parent.mkdir(parents=True, exist_ok=True)
        files[-1].write_text("{}\n", encoding="utf-8")
    files[1].with_name("journal.jsonl").write_text("{}\n", encoding="utf-8")  # no chat
    assert listed(r, home)[1:] == [
        f"claude-code  lead  {MAIN}  {lead}  exists yes  0.0 MB",
        f"  claude-code  teammate  a1  {files[0]}  exists yes  0.0 MB",
        f"  claude-code  teammate  w1  {files[1]}  exists yes  0.0 MB",
        f"  claude-code  teammate  w2  {files[2]}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {mate}  exists yes  0.0 MB",
        f"    claude-code  teammate  w3  {files[3]}  exists yes  0.0 MB",
    ]


def test_lead_without_chat_shows_its_teammates() -> None:
    r, home = stage_repo(
        [record("teammate", "a1", None, parent=MAIN, agent_id="a1", name="sub1"),
         record("lead", MATE + "02", None)],  # a teammate that wrote to the ledger
        ("claude-code", MAIN), ("claude-code", MATE + "02"))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    one: Path = chat(dev, MATE + "01", "exp1")
    two: Path = chat(chats(r, home), MATE + "02", "exp2",
                     start="2026-01-06T11:00:00.000Z")
    chat(dev, MATE + "03", "exp3", team="session-99999999")
    files: list[Path] = []
    for sid, n in ((MAIN, "a2"), (MATE + "01", "a3")):
        files.append(dev / sid / "subagents" / f"agent-{n}.jsonl")
        files[-1].parent.mkdir(parents=True)
        files[-1].write_text("{}\n", encoding="utf-8")
    assert listed(r, home) == [
        "S-1: 1 sessions (its claims and events); records: pm/sessions/records.jsonl",
        f"claude-code  lead  {MAIN}  no record",
        "  claude-code  teammate  sub1  no transcript recorded",
        f"  claude-code  teammate  a2  {files[0]}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp1  {one}  exists yes  0.0 MB",
        f"    claude-code  teammate  a3  {files[1]}  exists yes  0.0 MB",
        f"  claude-code  teammate  exp2  {two}  exists yes  0.0 MB",
    ]


def test_first_lines_of_a_chat_are_read_once() -> None:
    """Once per call, not once per lead: a project has many chats."""
    leads: list[str] = [f"0{n}a270a7-0000-4000-8000-00000000c1a0" for n in range(3)]
    r, home = stage_repo([], *(  # a teammate that wrote to the ledger stands there too
        ("claude-code", s) for s in (*leads, MATE + "00")))
    dev: Path = chats(r, home, "pm/worktrees/dev")
    for s in leads:
        chat(dev, s)
    mates: list[Path] = [
        chat(dev, f"{MATE}0{n}", f"exp{n}", team=f"session-{s[:8]}")
        for n, s in enumerate([*leads, "99999999"])
    ]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        "ledger_under_test", cx.stand.SCRIPTS / "ledger" / "cli.py")
    assert spec is not None and spec.loader is not None
    led: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules["ledger_under_test"] = led
    spec.loader.exec_module(led)
    opened: list[str] = []
    real: Callable[..., Any] = Path.open

    def count(self: Path, *args: object, **more: object) -> IO[Any]:
        opened.append(self.name)
        return real(self, *args, **more)

    out: io.StringIO = io.StringIO()
    env: dict[str, str] = {"CLAUDE_CONFIG_DIR": str(home / ".claude")}
    with mock.patch.dict(os.environ, env), mock.patch.object(Path, "open", count), \
            contextlib.redirect_stdout(out):
        assert led.main(["stage-sessions", "S-1", "--repo", str(r)]) == 0
    assert all(f"  exp{n}  " in out.getvalue() for n in range(3)), out.getvalue()
    assert [opened.count(m.name) for m in mates] == [1] * 4, opened
    # a lead's own chat once more, in full: whom it started
    assert [opened.count(f"{s}.jsonl") for s in leads] == [2] * 3, opened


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
