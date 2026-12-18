#!/usr/bin/env python3
"""Suite for the session records (DB-265, D-532..D-535). Run: python3 -I
test_sessions.py (PASS/FAIL per test).

The hooks append one line per session and teammate to pm/sessions/records.jsonl (a
folder that ignores itself, D-539) at its start
(hook.py `_note_session`), named by (harness, sid); every new ledger event carries
`harness`; `rk stage-sessions S-n` joins the two. Hook inputs come from the recorded
fixtures of test_codex_hook.py, test_opencode_hook.py and test_vibe_hook.py (loaded
through test_vibe_hook, with their clean environments); Claude Code has no fixture, so
its inputs are written in its documented shapes."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any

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
    own: str = home + MAIN + "/subagents/agent-at1-ab12.jsonl"
    start: dict[str, Any] = {
        **cc_sub(r, False), "transcript_path": lead_file, "agent_id": "at1-ab12",
        "agent_type": "t1",
    }
    stop: dict[str, Any] = {
        **start, "hook_event_name": "SubagentStop", "agent_transcript_path": own,
    }
    with oc.env(RK_HARNESS="claude-code", XDG_CACHE_HOME=cache()):
        rec: dict[str, Any] = hook_mod._session_record(start, teammate=True)
        assert (rec["transcript"], rec["name"], rec["agent_type"]) == (
            own, "t1", "t1"), rec
        assert hook_mod._session_record(stop, teammate=True)["transcript"] == own
        odd: dict[str, Any] = {**start, "agent_id": "ax-1", "agent_type": "t1"}
        assert hook_mod._session_record(odd, teammate=True)["name"] is None
        plain: dict[str, Any] = {**start, "agent_id": "a3c699a64e39d779b",
                                 "agent_type": "general-purpose"}
        assert hook_mod._session_record(plain, teammate=True)["name"] is None
        bare: dict[str, Any] = {**start, "transcript_path": "/nowhere/lead"}
        assert hook_mod._session_record(bare, teammate=True)["transcript"] is None
        both: dict[str, Any] = {**start, "agent_name": "pat"}
        assert hook_mod._session_record(both, teammate=True)["name"] == "pat"
        hook_mod._note_session(start, teammate=True)
        hook_mod._note_session(stop, teammate=True)
    got: list[dict[str, Any]] = records(r)
    assert [(x["sid"], x["name"], x["transcript"]) for x in got] == [
        ("at1-ab12", "t1", own)], got
    with oc.env(RK_HARNESS="codex"):  # not Claude Code: no derived path, no name
        cod: dict[str, Any] = {**start, "transcript_path": "/nowhere/rollout.jsonl"}
        rec = hook_mod._session_record({**cod, "agent_type": "t1"}, teammate=True)
        assert (rec["name"], rec["transcript"]) == (
            None, "/nowhere/rollout.jsonl"), rec
        rec = hook_mod._session_record(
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
        hook_mod._note_session(helper, teammate=True)
        hook_mod._note_session(helper, teammate=True)
        assert records(r) == [] and err.getvalue() == "", err.getvalue()
        start: dict[str, Any] = {**helper, "hook_event_name": "SubagentStart"}
        hook_mod._note_session(start, teammate=True)  # a typeless child's start
        hook_mod._note_session({**helper, "agent_transcript_path": str(
            cx.TMP / "x" / "subagents" / "agent-a51619641526fb3bd.jsonl")},
            teammate=True)
    assert [x["sid"] for x in records(r)] == ["a51619641526fb3bd"] * 2, records(r)
    c: Path = cx.ledger_repo()
    with oc.env(RK_HARNESS="codex", XDG_CACHE_HOME=cache()):
        hook_mod._note_session({**helper, "cwd": str(c)}, teammate=True)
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
    walk: Callable[[str], str] = hook_mod._kit_root
    walks: list[str] = []

    def count(root: str) -> str:
        walks.append(root)
        return walk(root)

    hook_mod._kit_root = count
    try:
        for where, lines in ((plain, 0), (bad, 1)):
            kid: dict[str, Any] = oc.rec("child-shell", where)
            stop: dict[str, Any] = {**kid, "agent_transcript_path": str(cx.TMP / "k")}
            err: io.StringIO = io.StringIO()
            walks.clear()
            with oc.env(RK_HARNESS="opencode", XDG_CACHE_HOME=cache()), \
                    contextlib.redirect_stderr(err):
                for _ in range(3):
                    hook_mod._note_session(kid, teammate=True, once=True)
                hook_mod._note_session(stop, teammate=True)
            assert len(walks) == 1, (where, walks)
            assert err.getvalue().count(NOT_WRITTEN) == lines, err.getvalue()
            assert err.getvalue().count("\n") == lines, err.getvalue()
        walks.clear()
        with oc.env(RK_HARNESS="opencode", XDG_CACHE_HOME=cache()):
            for _ in range(2):
                hook_mod._note_session(oc.rec("start", plain), teammate=False)
        assert len(walks) == 2, walks
    finally:
        hook_mod._kit_root = walk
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
        assert hook_mod._session_record(stop, teammate=True)["transcript"] is None
        start: dict[str, Any] = cx_sub(r, False)
        assert hook_mod._session_record(start, teammate=True)["transcript"] == start[
            "transcript_path"]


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
        hook_mod._note_session(kid, teammate=True, once=True)
        assert len(records(r)) == 1
        walk: Callable[[str], str] = hook_mod._kit_root

        def boom(root: str) -> str:
            raise AssertionError("the repo was looked for")

        hook_mod._kit_root = boom
        try:
            hook_mod._note_session(kid, teammate=True, once=True)
        finally:
            hook_mod._kit_root = walk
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
    sys.exit(main())
