#!/usr/bin/env python3
"""Tests for ledger/story (rk story). Run: python3 -I test_story.py (PASS/FAIL per test).

The story reads the derived index (persistence/sqlite), so every test builds a temp repo
from an invented ledger and points RK_INDEX_DIR at a temp dir."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import test_stand_in as stand  # noqa: E402
from ledger_lines import append, in_weeks, read, write  # noqa: E402


def load(name: str, file: str) -> ModuleType:
    """rk's module `name`, which is `file` of this tree and no installed rk's.
    rk.py, loaded by path first, makes the package research_kit known."""
    if "rk" not in sys.modules:
        spec: ModuleSpec | None = importlib.util.spec_from_file_location(
            "rk", stand.SCRIPTS / "rk.py"
        )
        assert spec is not None and spec.loader is not None
        rk: ModuleType = importlib.util.module_from_spec(spec)
        sys.modules["rk"] = rk
        spec.loader.exec_module(rk)
    mod: ModuleType = importlib.import_module(f"research_kit.scripts.{name}")
    assert Path(str(mod.__file__)).samefile(stand.SCRIPTS / file), mod
    return mod


story: ModuleType = load("ledger.trace.story", "ledger/trace/story.py")
story_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.trace.story"
)
story_overview: ModuleType = load("ledger.trace.overview", "ledger/trace/overview.py")
story_page: ModuleType = load("ledger.trace.page", "ledger/trace/page.py")
story_text: ModuleType = load("ledger.trace.text", "ledger/trace/text.py")
story_thread: ModuleType = load("ledger.trace.thread", "ledger/trace/thread.py")
trace_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.trace.way"
)
ledger_git: ModuleType = load("ledger.git.reading", "ledger/git/reading.py")
git_call_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.git_call"
)
kit_const: ModuleType = importlib.import_module("research_kit.scripts.constants")
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # hermetic: no claims
os.environ.pop("RK_SESSION_ID", None)  # read first by the core (arch1-r6 I6)
os.environ.pop("CODEX_THREAD_ID", None)  # a Codex shell sets it; read by the core
os.environ.pop("OPENCODE_SESSION_ID", None)  # an opencode shell sets it; same
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; rk looks the id up
os.environ.pop("RK_VIBE_PID", None)
# rk keeps the lines it wrote in its cache folder: never the real ~/.cache
_CACHE: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = _CACHE.name
for _var in git_call_mod.GIT_LOCAL_ENV:  # run inside a git hook
    os.environ.pop(_var, None)
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull  # no git setting of this computer
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

SID: str = "aaaaaaaa-1111-2222-3333-444444444444"
SID2: str = "bbbbbbbb-1111-2222-3333-444444444444"
PROJECT: str = "0123456789abcdef"  # the ledger of a test is in weekly files


def ev(
    ts: str, kind: str, eid: str, who: object = "lead", sid: object = SID,
    **f: object,
) -> str:
    """One ledger line; `ts` is `YYYY-MM-DDTHH:MM`."""
    obj: dict[str, Any] = {
        "ts": ts + ":00+01:00", "who": who, "ev": kind, "id": eid, "f": f,
        "kit": "0.2.10", "sid": sid,
    }
    return json.dumps(obj)


def add(
    ts: str, eid: str, typ: str, title: str, status: str, stage: str,
    owner: str = "lead", **f: object,
) -> str:
    return ev(
        ts, "add", eid, type=typ, title=title, status=status, owner=owner,
        stage=stage, note="n", links=f.pop("links", []), refs=[], **f,
    )


def ledger_lines() -> list[str]:
    """Four stages: S-1 and S-2 done, S-3 open and claimed, S-4 planned, plus one
    entry without a stage. D-3 replaces D-1."""
    a_py: dict[str, object] = {
        "path": "src/a.py", "old": "", "status": "A", "add": 120, "del": 0,
        "commit": "abc1234",
    }
    a_mod: dict[str, object] = {
        "path": "src/a.py", "old": "", "status": "M", "add": 10, "del": 3,
        "commit": "def5678",
    }
    b_py: dict[str, object] = {
        "path": "src/b.py", "old": "", "status": "A", "add": 50, "del": 0,
        "commit": "def5678",
    }
    return [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-core", "open", "",
            desc="Build the core. A second sentence."),
        add("2026-01-05T09:05", "D-1", "decision", "use plain text files", "done",
            "S-1", owner="user", desc="d"),
        add("2026-01-05T09:10", "T-1", "task", "parse the input", "open", "S-1",
            links=["D-1"], desc="d"),
        ev("2026-01-06T10:00", "set", "T-1", status="running"),
        add("2026-01-06T10:30", "D-2", "decision", "keep one writer", "done", "S-1",
            owner="user", links=["T-1"], desc="d"),
        add("2026-01-06T11:00", "T-2", "task", "try the slow path", "open", "S-1",
            links=["D-1"], desc="d"),
        ev("2026-01-07T09:00", "set", "T-1", status="done", files=[a_py],
           commits=["abc1234"]),
        add("2026-01-07T09:30", "DB-1", "debt", "no retry on failure", "open", "S-1",
            desc="d"),
        ev("2026-01-08T09:00", "set", "T-2", status="dropped", reason="too slow"),
        ev("2026-01-20T17:00", "set", "S-1", status="done", reason="all shipped"),
        add("2026-02-01T09:00", "S-2", "stage", "02-software-api", "open", "",
            desc="The API."),
        add("2026-02-01T09:10", "T-3", "task", "write the api", "open", "S-2",
            desc="d"),
        add("2026-02-02T10:00", "D-3", "decision", "use json lines", "done", "S-2",
            owner="user", links=["D-1"], desc="d", supersedes="D-1"),
        ev("2026-02-02T10:00", "set", "D-1", status="superseded",
           superseded_by="D-3"),
        ev("2026-02-05T09:00", "set", "T-3", status="done", files=[a_mod, b_py],
           commits=["def5678"], who="hook", sid=SID2),
        ev("2026-02-10T17:00", "set", "S-2", status="done"),
        add("2026-03-02T09:00", "S-3", "stage", "03-software-viewer", "open", "",
            desc="The viewer."),
        ev("2026-03-02T09:01", "claim", "S-3", session=SID),
        add("2026-03-02T09:10", "T-4", "task", "build the page", "open", "S-3",
            owner="arch", desc="d"),
        ev("2026-03-02T09:11", "set", "T-4", status="running"),
        add("2026-03-03T09:00", "T-5", "task", "decide the <layout> & more", "open",
            "S-3", owner="user", desc="d"),
        add("2026-03-03T09:30", "D-4", "decision", "no build step for the page",
            "done", "S-3", owner="user", links=["T-4"], desc="d"),
        add("2026-03-04T09:00", "DF-1", "deferred", "maybe later", "open", "",
            desc="d"),
        add("2026-03-05T09:00", "S-4", "stage", "software-later", "planned", "",
            desc="d"),
    ]


@contextlib.contextmanager
def tmpdir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as d:
        yield Path(d).resolve()


@contextlib.contextmanager
def env(**values: str) -> Iterator[None]:
    old: dict[str, str | None] = {k: os.environ.get(k) for k in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def mk_repo(tmp: Path, lines: list[str], project: str = PROJECT) -> Path:
    """A repo with `lines`, in weekly files; in one file for project ""."""
    repo: Path = tmp / "repo"
    write(repo, in_weeks(lines) if project else lines, project)
    return repo


@contextlib.contextmanager
def fixture(
    lines: list[str] | None = None, project: str = PROJECT
) -> Iterator[tuple[Path, Any]]:
    """A temp repo and an open index on it (RK_INDEX_DIR in the temp dir)."""
    with tmpdir() as tmp, env(RK_INDEX_DIR=str(tmp / "idx")):
        repo: Path = mk_repo(
            tmp, ledger_lines() if lines is None else lines, project
        )
        rkindex: ModuleType = importlib.import_module(
            "research_kit.scripts.ledger.persistence.reading"
        )
        con: Any = rkindex.open_index(repo)
        try:
            yield repo, con
        finally:
            con.close()


def make(
    lines: list[str] | None = None, stage: str = ""
) -> dict[str, Any]:
    """data.build over a temp repo made from `lines` (the standard fixture)."""
    with fixture(lines) as (_repo, con):
        return story_mod.build(con, stage)


def stage_of(s: dict[str, Any], sid: str) -> dict[str, Any]:
    (one,) = [x for x in s["stages"] if x["id"] == sid]
    return one


def test_the_story_goes_by_time() -> None:  # D-655
    """A git pull puts the lines of one computer below those of the other: the story,
    its releases and a trace are the same as in a ledger written on one."""
    lines: list[str] = [
        *release_lines(),
        ev("2026-03-06T09:00", "set", "S-3", status="done"),
        ev("2026-03-07T09:00", "set", "S-3", status="open"),
    ]
    want: dict[str, Any] = make(lines)
    assert want["releases"] and want["since_release"], want
    for cut in (4, 11, 15, len(lines) - 1):
        pulled: list[str] = lines[:1] + lines[cut:] + lines[1:cut]
        assert make(pulled) == want, cut
        with fixture(lines) as (_, one), fixture(pulled) as (_, two):
            assert trace_mod.trace(one, "D-1") == trace_mod.trace(two, "D-1"), cut


def test_stage_digest() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_mod.build(con)
    s1: dict[str, Any] = stage_of(s, "S-1")
    assert s1["made"] == {"done": 1, "dropped": 1, "open": 0}, s1["made"]
    assert s1["chapter"]["open"] == 1, s1["chapter"]
    assert s1["files"] == [], s1["files"]  # one new file: says nothing to a human
    assert s1["files_more"] == 0 and s1["files_coverage"] == [1, 1], s1
    s2: dict[str, Any] = stage_of(s, "S-2")
    # only the file that was changed (both added to and cut), not the new b.py
    assert s2["files"] == [{"path": "src/a.py", "add": 10, "del": 3}], s2["files"]
    assert s2["sessions"] == ["aaaaaaaa", "bbbbbbbb"], s2["sessions"]
    # the chapter says it, and with --full too it is the only place of a stage
    rows: dict[str, list[str]] = dict(story_text.chapter_rows(s2))
    assert rows["Files"] == ["src/a.py +10 -3"], rows
    assert rows["Entries"] == ["2: 1 D, 1 T; 4 active days, 2 sessions"], rows
    full: str = "\n" + story_text.render_text(s, full=True)
    assert [full.count(f"\nS-{n} ") for n in (1, 2, 3, 4)] == [1, 1, 1, 1], full


def release_lines() -> list[str]:
    """The fixture plus two releases (D-3 is 0.2.9, the stage S-3 is 0.2.10) and
    two decisions and a task after the newest."""
    return ledger_lines() + [
        ev("2026-02-10T18:00", "set", "D-3", milestone="0.2.9"),
        add("2026-03-04T09:00", "T-9", "task", "before the release", "done", "S-3"),
        ev("2026-03-05T08:00", "set", "S-3", milestone="0.2.10"),
        add("2026-03-05T09:00", "T-10", "task", "after the release", "done", "S-3"),
        add("2026-03-05T09:05", "D-9", "decision", "after too", "done", "S-3",
            owner="user"),
        add("2026-03-05T09:06", "D-10", "decision", "and a second one", "done", "S-3",
            owner="user"),
    ]


def releases_line(text: str) -> str:
    """The one line of releases; the size of the project stands right under it."""
    lines: list[str] = text.splitlines()
    (k,) = [n for n, ln in enumerate(lines) if ln.startswith("releases: ")]
    assert lines[k + 1].startswith("story: "), lines[k:]
    return lines[k]


def test_releases_from_milestone() -> None:
    """R-17 / I-7: an entry with a `milestone` is a release; newest first, name,
    date, id, stage; what happened since the newest."""
    with fixture(release_lines()) as (_repo, con):
        s: dict[str, Any] = story_mod.build(con)
    json.dumps(s)
    assert s["releases"] == [
        {"name": "0.2.10", "date": "2026-03-02", "id": "S-3", "stage": "S-3"},
        {"name": "0.2.9", "date": "2026-02-02", "id": "D-3", "stage": "S-2"},
    ], s["releases"]
    # after S-3's own add (its date): T-9, T-10 done; D-4, D-9, D-10 made
    assert s["since_release"] == {"name": "0.2.10", "done": 2, "decisions": 3}, s
    assert stage_of(s, "S-3")["releases"] == ["0.2.10"]
    assert stage_of(s, "S-2")["releases"] == ["0.2.9"]
    assert stage_of(s, "S-1")["releases"] == []
    assert releases_line(story_text.render_text(s)) == (
        "releases: 0.2.10 2026-03-02 (S-3) | 0.2.9 2026-02-02 (D-3); "
        "since 0.2.10: 2 done, 3 decisions"
    ), story_text.render_text(s)
    text: str = story_text.render_text(s)
    assert "\nS-2 02-software-api   1 Feb - 10 Feb, released 0.2.9\n" in text, text
    # a card leads to the stage of its release only in a page that has that stage
    for told in (s, make(release_lines(), "S-2"), make(release_lines(), "S-1")):
        page: str = story_page.render_html(told)
        links: set[str] = set(re.findall(r'href="#([^"]*)"', page))
        assert links <= set(re.findall(r'id="([^"]*)"', page)), links
        assert links == {f"chapter-{b['id']}" for b in told["stages"]
                         if b["releases"]}, links


def trace_lines() -> list[str]:
    """A small lineage: DF-1 led to D-1, which led to D-2 (replaced by D-3), which
    T-1 built; T-2 followed T-1 (running), DB-1 was raised by T-1 (open), D-4
    came after T-2 and D-3."""
    store: dict[str, object] = {
        "path": "src/store.py", "old": "", "status": "A", "add": 50, "del": 0,
        "commit": "abc1234",
    }
    fix: dict[str, object] = {
        "path": "src/store.py", "old": "", "status": "M", "add": 5, "del": 2,
        "commit": "def5678",
    }
    return [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-core", "open", "",
            desc="Build the core."),
        add("2026-01-05T09:01", "DF-1", "deferred", "no storage yet", "open", "S-1"),
        add("2026-01-05T09:02", "D-1", "decision", "use plain files", "done", "S-1",
            owner="user", links=["DF-1"], desc="First sentence. Second one. Third.",
            legacy_id="01/SPEC"),
        add("2026-01-05T09:03", "D-2", "decision", "keep one writer", "superseded",
            "S-1", owner="user", links=["D-1"], superseded_by="D-3"),
        add("2026-01-05T09:04", "T-1", "task", "write the store", "done", "S-1",
            links=["D-2"], branch="task-store", commits=["abc1234"], files=[store]),
        add("2026-01-06T09:00", "T-2", "task", "fix the store", "running", "S-1",
            links=["T-1"], files=[fix], commits=["def5678"]),
        add("2026-01-06T09:01", "DB-1", "debt", "no locking", "open", "S-1",
            links=["T-1"]),
        add("2026-01-06T09:02", "D-3", "decision", "one writer per file", "done",
            "S-1", owner="user", links=["D-2"], supersedes="D-2"),
        add("2026-01-07T09:00", "D-4", "decision", "later ruling", "done", "S-1",
            owner="user", links=["D-3", "T-2"], pin=True),
    ]


def ids(tr: dict[str, Any], side: str = "") -> list[str]:
    return [n["id"] for n in tr["nodes"] if not side or n["side"] == side]


def node_of(tr: dict[str, Any], eid: str) -> dict[str, Any]:
    (one,) = [n for n in tr["nodes"] if n["id"] == eid]
    return one


def test_trace_entry_up_and_down() -> None:  # C25
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-1")
    json.dumps(tr)
    assert (tr["root"], tr["kind"]) == ("T-1", "entry"), tr["root"]
    assert ids(tr, "up") == ["D-2", "D-1"], tr["nodes"]  # D-2, then behind it
    d2, d1 = node_of(tr, "D-2"), node_of(tr, "D-1")
    assert (d2["depth"], d2["label"], d2["parent"]) == (1, "RULED BY?", "T-1"), d2
    assert (d1["depth"], d1["label"], d1["parent"]) == (2, "RULED BY", "D-2"), d1
    assert sorted(ids(tr, "down")) == ["D-4", "DB-1", "T-2"], tr["nodes"]
    assert node_of(tr, "T-2")["label"] == "THEN", "a task after a task"
    assert node_of(tr, "DB-1")["label"] == "RAISED"
    d4: dict[str, Any] = node_of(tr, "D-4")
    assert (d4["depth"], d4["label"], d4["parent"]) == (2, "DECIDED AFTER", "T-2"), d4
    assert d4["pin"] is True, d4
    both: list[str] = [  # a task that rests on the old decision and the one in force
        *trace_lines(),
        add("2026-01-08T09:00", "T-3", "task", "a new store", "open", "S-1",
            rests_on="D-2, D-3"),
    ]
    with fixture(both) as (_repo, con):
        text: str = trace_mod.render_trace(trace_mod.trace(con, "T-3"))
    rows: list[str] = [x for x in text.splitlines() if x.startswith("    D-")]
    assert [x.split()[0] for x in rows] == ["D-3", "D-2"], text
    assert "superseded by D-3" in rows[1] and "superseded" not in rows[0], text
    assert "D-3" not in ids(tr), "D-3 only replaces D-2: a chain, not a branch"
    assert tr["open_ends"] == ["T-2", "DB-1"], tr["open_ends"]
    assert {(x["parent"], x["id"]) for x in tr["nodes"]} == {
        ("T-1", "D-2"), ("D-2", "D-1"), ("T-1", "T-2"), ("T-1", "DB-1"),
        ("T-2", "D-4")}, tr["nodes"]
    h: dict[str, Any] = tr["head"]
    assert (h["id"], h["status"], h["stage"]["id"]) == ("T-1", "done", "S-1"), h
    assert tr["cut"] == [], tr["cut"]
    with fixture(trace_lines()) as (_repo, con):  # a replaced decision says by what
        assert trace_mod.trace(con, "D-2")["head"]["in_force"] == "D-3"


def check_lines() -> list[str]:
    """D-1 built by T-1 (checked by two reviews), T-2 (a checked text) and T-3 (a
    hub with one review); T-4 is open, T-5 done with nothing said."""
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "the ruling", "done", "S-1"),
    ]
    for k, who in ((1, "exp33"), (2, "exp34"), (3, "exp35"), (4, "exp36"),
                   (5, "exp37")):
        lines.append(add(f"2026-01-05T09:1{k}", f"T-{k}", "task", f"task {k}",
                         "open", "S-1", who, links=["D-1"]))
    lines += [
        ev("2026-01-06T09:00", "set", "T-1", status="done", checked=""),
        ev("2026-01-06T09:00", "set", "T-2", status="done",
           checked="user looked\nat the plot"),
        ev("2026-01-06T09:00", "set", "T-3", status="done", checked=""),
        ev("2026-01-06T09:00", "set", "T-5", status="done", checked=""),
        add("2026-01-07T09:00", "T-10", "task", "look at T-1", "done", "S-1",
            "crit38", links=["T-1"]),
        add("2026-01-07T09:01", "T-11", "task", "Review: the first build", "running",
            "S-1", "senior2", links=["D-1"]),
        ev("2026-01-07T09:02", "set", "T-1", links=["D-1", "T-11"]),  # other way
        add("2026-01-07T09:03", "T-12", "task", "write the review page", "open",
            "S-1", "exp2", links=["T-1"]),
        add("2026-01-07T09:04", "T-13", "task", "review again", "dropped", "S-1",
            "blind1", links=["T-1"]),
        add("2026-01-07T09:05", "T-14", "task", "review T-3", "done", "S-1",
            "crit42", links=["T-3"]),
    ]
    for k in range(20, 33):  # T-3 has more than HUB links
        lines.append(add(f"2026-01-08T09:{k}", f"DB-{k}", "debt", f"debt {k}",
                         "open", "S-1", links=["T-3"]))
    return lines


def test_trace_names_builder_and_check() -> None:  # T-561
    with fixture(check_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "D-1", depth=1)
        head: dict[str, Any] = trace_mod.trace(con, "T-1")["head"]
        review: dict[str, Any] = trace_mod.trace(con, "T-10")
    nodes: dict[str, dict[str, Any]] = {n["id"]: n for n in tr["nodes"]}
    t1: dict[str, Any] = nodes["T-1"]
    assert t1["built"] == "exp33" and head["built"] == "exp33", t1
    assert t1["checks"] == head["checks"] == [  # finished ones, no dropped one
        {"id": "T-10", "owner": "crit38", "status": "done", "by": "crit38"}], t1
    assert t1["pending"] == [  # one that runs is no check yet
        {"id": "T-11", "owner": "senior2", "status": "running", "by": ""}], t1
    assert t1["checked"] == "", t1  # "done, not checked" is no check
    assert (nodes["T-2"]["checks"], nodes["T-2"]["checked"]) == (
        [], "user looked\nat the plot"), nodes["T-2"]
    # a hub is not walked through; its check is still named
    assert [c["id"] for c in nodes["T-3"]["checks"]] == ["T-14"], nodes["T-3"]
    assert (nodes["T-4"]["checks"], nodes["T-4"]["checked"]) == ([], ""), nodes
    assert "built" not in tr["head"], "a decision has no builder"
    assert review["head"]["checks"] == [], "not the task it reviewed"
    json.dumps(tr)
    text: str = trace_mod.render_trace(tr)
    lines: dict[str, str] = {
        ln.split(": ", 1)[1].split()[0]: ln for ln in text.splitlines()
        if ": T-" in ln or ": DB-" in ln
    }
    rows: list[str] = [ln.strip() for ln in text.splitlines()]
    for want in (
        "| built by exp33, checked by crit38? (T-10), review running: T-11?",
        "| built by exp34, checked: user looked at the plot",  # recorded: no guess
        "| built by exp35, checked by crit42? (T-14)",
        "| built by exp37, no check recorded",
    ):
        assert any(r.endswith(want) for r in rows), (want, text, lines)
    # T-4 is open: nobody has built it yet
    assert any(r.startswith("T-4 ") and r.endswith("| owner: exp36")
               for r in rows), text
    assert all("|" not in r for r in rows if r.startswith(("T-10 ", "T-11 "))), text
    with fixture(check_lines()) as (_repo, con):
        own: str = trace_mod.render_trace(trace_mod.trace(con, "T-1"))
    assert own.splitlines()[0].endswith(
        "| built by exp33, checked by crit38? (T-10), review running: T-11?"), own
    assert "  CHECKED BY?" in own.splitlines(), own


def test_trace_hub_guard_and_caps() -> None:
    """A node with more than 12 links is listed, not walked through; 30 nodes at
    most; 40 lines at most; a cut says why."""
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-core", "open", ""),
        add("2026-01-05T09:01", "D-2", "decision", "behind the hub", "done", "S-1"),
        add("2026-01-05T09:02", "D-1", "decision", "the hub", "done", "S-1",
            owner="user", links=["D-2"]),
    ]
    for k in range(1, 15):
        lines.append(add(f"2026-01-06T09:{k:02d}", f"T-{k}", "task", f"task {k}",
                         "done", "S-1", links=["D-1"]))
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-3")
        hub: dict[str, Any] = trace_mod.trace(con, "D-1")
    assert ids(tr) == ["D-1"], tr["nodes"]  # up one step, then no further
    assert tr["cut"] == [{"id": "D-1", "why": "hub: 15 links"}], tr["cut"]
    assert "not expanded: D-1 (hub: 15 links)" in trace_mod.render_trace(tr)
    assert len(hub["nodes"]) == 15, len(hub["nodes"])  # the root is always walked
    chain: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "")]
    for k in range(1, 41):
        chain.append(add(f"2026-01-05T10:{k:02d}", f"T-{k}", "task", f"step {k}",
                         "open", "S-1", links=[f"T-{k - 1}"] if k > 1 else []))
    with fixture(chain) as (_repo, con):
        big: dict[str, Any] = trace_mod.trace(con, "T-1", depth=40)
    assert len(big["nodes"]) == 30 and big["cut"], (len(big["nodes"]), big["cut"])
    assert big["cut"][0] == {"id": "T-32", "why": "node cap", "side": "down"}, big["cut"]
    text: str = trace_mod.render_trace(big)
    assert len(text.splitlines()) <= 40, len(text.splitlines())
    assert "not expanded: T-32 (node cap)" in text, text
    open_ends: str = [ln for ln in text.splitlines() if ln.startswith("open ends")][0]
    assert open_ends.endswith(" +22"), open_ends  # 8 ids, then the count


def test_trace_path() -> None:
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "src/store.py")
        text: str = trace_mod.render_trace(tr)
        same: dict[str, Any] = trace_mod.trace(con, "./src/store.py")
        assert trace_mod.trace(con, str(_repo / "src/store.py"))["nodes"], _repo
        none: dict[str, Any] = trace_mod.trace(con, "src/nothing.py")
    assert (tr["root"], tr["kind"]) == ("src/store.py", "path"), tr["root"]
    assert [n["id"] for n in tr["nodes"] if n["depth"] == 1] == ["T-2", "T-1"], tr
    t1: dict[str, Any] = node_of(tr, "T-1")
    assert (t1["add"], t1["del"], t1["commit"]) == (50, 0, "abc1234"), t1
    d2: dict[str, Any] = node_of(tr, "D-2")
    assert (d2["parent"], d2["label"]) == ("T-1", "RULED BY?"), tr["nodes"]
    assert [n["id"] for n in same["nodes"]] == [n["id"] for n in tr["nodes"]]
    assert none["nodes"] == [], none
    lines: list[str] = text.splitlines()
    assert lines[0] == (
        "src/store.py  named by 2 entries (file trail: 2 traced, 0 by reference "
        "only)"), lines[0]
    assert lines[1].startswith("  CHANGED BY  T-2 task running (lead) fix the store")
    assert " +5 -2 " in lines[1] and " +50 -0 " in lines[2], lines[:4]
    assert "      RULED BY?: D-2 decision" in text, text
    assert "no entry names this path" in trace_mod.render_trace(none)
    with fixture(trace_lines()) as (_repo, con):  # any name that `rk show` takes
        for word, eid in (("01/SPEC", "D-1"), ("01-software-core", "S-1"),
                          ("01", "S-1")):
            assert trace_mod.trace(con, word)["root"] == eid, word
    old: list[str] = [  # an imported stage and a shelved one
        add("2026-02-07T09:00", "T-1", "task", "its work", "done", "S-1"),
        add("2026-02-08T09:00", "S-2", "stage", "b", "open", ""),
        add("2026-02-08T09:01", "T-2", "task", "waits", "open", "S-2"),
        ev("2026-02-09T09:00", "set", "S-2", status="shelved", reason="later"),
        add("2026-12-20T09:00", "S-1", "stage", "a", "done", "", imported=True),
    ]
    with fixture(old) as (_repo, con):
        for eid, want in (("T-1", "in S-1 (done 2026-02-07)"),
                          ("T-2", "in S-2 (shelved 2026-02-09)")):
            said: str = trace_mod.render_trace(trace_mod.trace(con, eid))
            assert want in said, said


def found_and_fixed(*more: str, fixes: bool = True) -> list[str]:
    """D-1 led to T-1, which found DB-1 and repairs it, as T-2 does later; `more`
    lines follow. Without `fixes` no task says that it repairs a debt."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    mine: dict[str, str] = {"fixes": "DB-1"} if fixes else {}
    return [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "D-1", "decision", "build it", "done", "S-1"),
        add(at(2), "T-1", "task", "builds, finds, fixes", "done", "S-1",
            links=["D-1", "DB-1"], **mine),
        add(at(3), "DB-1", "debt", "the fault", "open", "S-1", links=["T-1"]),
        add(at(4), "T-2", "task", "fixes the rest", "done", "S-1", links=["DB-1"],
            **mine),
        *more,
    ]


def lineage(tr: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """Parent, side, label and id of each node."""
    return [(n["parent"], n["side"], n["label"], n["id"]) for n in tr["nodes"]]


def test_trace_says_what_came_of_an_entry_without_cards() -> None:  # DB-390
    """A task shows its commits whatever its status, those of the list of old commits
    too, each once; a debt the review that its refs name; each says what is missing. A
    stage has members, so nothing is said of it."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(1), "T-1", "task", "stored", "done", "", commits=["aaaa111"]),
        add(at(2), "T-2", "task", "named in a commit", "done", ""),
        add(at(3), "T-3", "task", "nothing", "done", ""),
        add(at(4), "T-4", "task", "goes on", "open", ""),
        ev(at(5), "add", "DB-1", type="debt", title="seen", status="open",
           owner="lead", stage="", note="n", links=[],
           refs=["pm/notes/critic_review_x.md"]),
        ev(at(6), "add", "DB-2", type="debt", title="not seen", status="open",
           owner="lead", stage="", note="n", links=[], refs=["fig/preview.png"]),
        ev(at(6), "add", "DB-4", type="debt", title="told", status="open",
           owner="lead", stage="", note="n", links=[], refs=["pm/Reviewer_2.md"]),
        add(at(6), "DB-3", "debt", "gone", "done", "", commits=["cccc111", "dddd111"]),
        add(at(6), "T-5", "task", "runs", "running", "", commits=["eeee111"]),
        add(at(6), "T-6", "task", "in both", "done", "", commits=["ffff222"]),
        add(at(6), "S-1", "stage", "01-software-x", "open", ""),
    ]
    with fixture(lines) as (_repo, con):
        book: Any = importlib.import_module(
            "research_kit.scripts.ledger.persistence.sqlite.book")
        old: list[str] = [
            f"{h}:{i}:{book.Book(book.Lent(con)).uid(i)}"
            for h, i in (("bbbb22223333", "T-2"), ("ffff22223333", "T-6"))]
    lines.append(add(at(7), "E-1", "event", "old commits", "done", "",
                     old_commits=", ".join(old)))
    want: dict[str, tuple[str, str]] = {
        "T-1": ("came", "commit aaaa111"),
        "T-2": ("came", "commit bbbb2222"),
        "T-3": ("came", "no commit linked"),
        "T-4": ("came", "nothing linked after it yet"),
        "DB-1": ("reason", "review: critic_review_x.md"),
        "T-5": ("came", "commit eeee111"),
        "T-6": ("came", "commit ffff222"),
        "DB-2": ("reason", "no review linked"),
        "DB-4": ("reason", "review: Reviewer_2.md"),
        "DB-3": ("came", "commits cccc111, dddd111"),
    }
    with fixture(lines) as (_repo, con):
        for root, (field, said) in want.items():
            tr: dict[str, Any] = trace_mod.trace(con, root)
            assert tr["head"][field] == said, (root, tr["head"])
            assert f"  {said}" in trace_mod.render_trace(tr).splitlines(), root
        up: dict[str, Any] = trace_mod.trace(con, "T-3", side="up")
        stage: dict[str, Any] = trace_mod.trace(con, "S-1")
    assert "came" not in up["head"], "what was not walked is not called empty"
    assert "came" not in stage["head"], stage["head"]


def test_trace_from_each_end_of_a_repair() -> None:
    """The decision, the task and the debt that it found and repairs: each trace has the
    other two, every entry once, and each label is true of the entry over it."""
    want: dict[str, list[tuple[str, str, str, str]]] = {
        "D-1": [("D-1", "down", "BUILT BY?", "T-1"),
                ("T-1", "down", "REPAIRS", "DB-1")],
        "T-1": [("T-1", "up", "RULED BY?", "D-1"), ("T-1", "up", "REPAIRS", "DB-1"),
                ("DB-1", "up", "BUILT BY", "T-2")],
        "DB-1": [("DB-1", "down", "BUILT BY", "T-1"), ("T-1", "down", "RULED BY?", "D-1"),
                 ("DB-1", "down", "BUILT BY", "T-2")],
        # the other task of its debt, whichever of the two is older
        "T-2": [("T-2", "up", "REPAIRS", "DB-1"), ("DB-1", "up", "BUILT BY", "T-1")],
    }
    with fixture(found_and_fixed()) as (_repo, con):
        for root, nodes in want.items():
            assert lineage(tr := trace_mod.trace(con, root)) == nodes, (root, lineage(tr))
        up: dict[str, Any] = trace_mod.trace(con, "T-1", side="up")
        down: dict[str, Any] = trace_mod.trace(con, "T-1", side="down")
        text: str = trace_mod.render_trace(trace_mod.trace(con, "DB-1"))
    assert lineage(up) == want["T-1"] and down["nodes"] == [], (up, down)
    assert "    T-1 task done" in text and "      RULED BY?: D-1 " in text, text


def test_trace_says_the_same_certainty_from_both_ends() -> None:  # DB-369
    """A link reads as recorded, as guessed or as a mere link from both of its entries;
    a word that only tells the order in time is never a guess."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "D-1", "decision", "names nobody", "done", "S-1"),
        add(at(2), "D-2", "decision", "names T-2", "done", "S-1", then="T-2"),
        add(at(3), "DB-1", "debt", "the fault", "open", "S-1"),
        add(at(4), "DF-1", "deferred", "for later", "open", "S-1"),
        add(at(5), "T-1", "task", "part one", "done", "S-1",
            links=["D-1", "D-2", "DB-1", "DF-1"]),
        add(at(6), "T-2", "task", "part two", "done", "S-1", links=["D-2"],
            fixes="DB-1"),
        add(at(7), "T-3", "task", "Review: both", "done", "S-1",
            links=["D-1", "D-2", "DB-1", "T-1"]),
        add(at(8), "D-3", "decision", "after it", "done", "S-1", links=["D-1", "T-1"]),
        add(at(9), "E-1", "event", "it happened", "done", "S-1", links=["D-1"]),
        add(at(10), "DF-2", "deferred", "put off", "open", "S-1",
            links=["D-1", "DB-1"]),
        add(at(11), "T-4", "task", "after the event", "done", "S-1", links=["E-1"]),
    ]
    with fixture(lines) as (_repo, con):
        for old, new, down, up in (  # the same pairs as in ui/src/lib/trace.test.ts
            ("D-2", "T-2", "BUILT BY", "RULED BY"),
            ("DB-1", "T-2", "BUILT BY", "REPAIRS"),
            ("D-1", "T-1", "BUILT BY?", "RULED BY?"),
            ("DF-1", "T-1", "BUILT BY?", "BECAUSE OF?"),
            ("D-2", "T-1", "LINKED", "LINKED"),
            ("DB-1", "T-1", "LINKED", "LINKED"),
            ("D-1", "T-3", "CHECKED BY?", "RULED BY?"),
            ("D-2", "T-3", "CHECKED BY?", "RULED BY?"),
            ("DB-1", "T-3", "CHECKED BY?", "BECAUSE OF?"),
            ("T-1", "T-3", "CHECKED BY?", "FOLLOWS"),
            ("T-1", "D-3", "DECIDED AFTER", "FOLLOWS"),
            ("D-1", "D-3", "DECIDED AFTER", "RULED BY"),
            ("D-1", "E-1", "LATER", "RULED BY"),
            ("D-1", "DF-2", "RAISED", "RULED BY"),
            ("DB-1", "DF-2", "RAISED", "BECAUSE OF"),
            ("E-1", "T-4", "BUILT BY?", "EARLIER"),
        ):
            got: tuple[str, str] = (
                node_of(trace_mod.trace(con, old, depth=1), new)["label"],
                node_of(trace_mod.trace(con, new, depth=1), old)["label"])
            assert got == (down, up), (old, new, got)


# ---- the overview: strip, chapters, threads (T-521) -------------------------


@contextlib.contextmanager
def project() -> Iterator[tuple[Path, Callable[..., str]]]:
    """An empty project and `rk`, which runs one of rk's own commands in it and
    gives what it printed; a refusal fails the test."""
    ledger: ModuleType = load("ledger.cli", "ledger/cli.py")
    with tmpdir() as tmp, env(RK_INDEX_DIR=str(tmp / "idx")):
        repo: Path = mk_repo(tmp, [])

        def rk(*argv: str) -> str:
            out: io.StringIO = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc: int = ledger.main([*argv, "--repo", str(repo)])
            assert rc == 0, (argv, out.getvalue())
            return out.getvalue()

        yield repo, rk


@contextlib.contextmanager
def index_of(repo: Path) -> Iterator[Any]:
    con: Any = load("ledger.persistence.reading", "ledger/persistence/reading.py").open_index(repo)
    try:
        yield con
    finally:
        con.close()


def built(repo: Path, **kw: str) -> dict[str, Any]:
    with index_of(repo) as con:
        return story_mod.build(con, repo=repo, **kw)


def thread_of(repo: Path, sid: str) -> dict[str, Any]:
    with index_of(repo) as con:
        t: dict[str, Any] = story_thread.thread(con, repo, sid)
    json.dumps(t)
    return t


def decide(rk: Callable[..., str], title: str, *more: str, then: str = "") -> None:
    """A decision of the user; `then`: what follows, else nothing."""
    rk("add", "decision", title, "--owner", "user", "--desc", "d", "--then",
       then or "nothing:said", "--because", f"why {title}", *more)


def task(rk: Callable[..., str], title: str, *more: str) -> None:
    rk("add", "task", title, "--note", "n", "--desc", "d", *more)


def stage(rk: Callable[..., str], name: str, sid: str, come_from: str) -> None:
    rk("add", "stage", name, "--desc", "d")
    rk("stage-open", sid, "--why", f"we need {name}", "--why-by", "user", "--from",
       come_from)


def result(
    rk: Callable[..., str], repo: Path, sid: str, draft: str, verdicts: str
) -> None:
    file: Path = repo / "text.txt"
    file.write_text(draft)
    rk("stage-result", sid, "--file", str(file), "--who", "writer")
    if verdicts:
        file.write_text(verdicts)
        rk("stage-result", sid, "--verdicts", str(file), "--who", "checker")


def sign_off(rk: Callable[..., str], sid: str, did: str, *more: str) -> None:
    decide(rk, f"sign-off {sid}", "--link", sid)
    rk("stage-close", sid, "--sign-off", did, *more)


def git(repo: Path, *args: str) -> str:
    """git in a throwaway repo, without a setting of this computer."""
    r: subprocess.CompletedProcess[str] = subprocess.run(
        ["git", "-c", "user.name=tester", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo, capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 0, (args, r.stdout, r.stderr)
    return r.stdout.strip()


def commit(repo: Path, message: str) -> str:
    """The short hash of a new commit with `message`."""
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "--short", "HEAD")


VISIT: str = "2026-01-06T12:00:00+01:00"


def strip_lines() -> list[str]:
    """What was there at VISIT, then one of each thing that can happen."""
    t: str = "2026-01-06T13:"
    return [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-a", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "old rule", "done", "S-1"),
        add("2026-01-05T09:02", "T-1", "task", "old work", "done", "S-1"),
        add("2026-01-05T09:03", "T-2", "task", "the work", "open", "S-1"),
        ev(t + "00", "set", "T-2", status="running"),
        add(t + "01", "D-2", "decision", "new rule", "done", "S-1", links=["D-1"],
            supersedes="D-1"),
        ev(t + "01", "set", "D-1", status="superseded", superseded_by="D-2"),
        ev(t + "02", "set", "T-2", note="nothing happened"),
        ev(t + "03", "set", "T-2", status="done", checked=""),
        add(t + "04", "DB-1", "debt", "a debt", "open", "S-1"),
        ev(t + "05", "set", "DB-1", status="shelved", reason="later"),
        add(t + "06", "T-3", "task", "not needed", "open", "S-1"),
        ev(t + "07", "set", "T-3", status="dropped", reason="no"),
        add(t + "08", "E-1", "event", "compact first", "done", "S-1"),
        add(t + "09", "E-2", "event", "a new laptop", "done", "S-1", pin=True),
        add(t + "10", "T-4", "task", "finished too early", "open", "S-1"),
        ev(t + "11", "set", "T-4", status="done", checked=""),
        ev(t + "12", "set", "T-4", status="open"),
        ev(t + "13", "set", "S-1", status="done"),
        add(t + "14", "S-2", "stage", "software-b", "planned", ""),
        ev(t + "15", "set", "S-2", status="open"),
        ev(t + "16", "set", "T-2", milestone="1.0"),
        add(t + "17", "E-3", "event", "by mistake", "done", "S-1"),
        ev(t + "18", "set", "E-3", status="dropped", reason="no"),
    ]


def test_strip_kinds_and_default_filter() -> None:
    with fixture(strip_lines()) as (repo, con):
        st: dict[str, Any] = story_mod.build(con, visit=VISIT)["strip"]
    assert (st["since"], st["known"]) == (VISIT, True), st
    got: list[tuple[str, str, str, bool]] = [
        (x["id"], x["kind"], x["what"], x["shown"]) for x in st["items"]
    ]
    assert got == [
        ("T-2", "other", "started", False),
        ("D-2", "decision", "decided", True),
        ("D-1", "decision", "superseded by D-2", True),
        ("T-2", "done", "finished", True),
        ("DB-1", "other", "added", False),
        ("DB-1", "dropped", "put aside", True),
        ("T-3", "other", "added", False),
        ("T-3", "dropped", "dropped", True),
        ("E-1", "event", "happened", False),  # an event shows when it is pinned
        ("E-2", "event", "happened", True),
        ("T-4", "other", "reopened", False),  # it is not finished any more
        ("S-1", "stage", "closed", True),
        ("S-2", "other", "planned", False),
        ("S-2", "stage", "opened", True),
        ("T-2", "release", "released 1.0", True),  # at 13:16, when it was marked
    ], got
    assert st["items_total"] == 15, st["items_total"]
    assert st["counts"] == {"other": 5, "decision": 2, "done": 1, "release": 1,
                            "dropped": 2, "event": 2, "stage": 2}, st["counts"]
    first: dict[str, Any] = st["items"][1]
    assert first == {
        "ts": "2026-01-06T13:01:00+01:00", "kind": "decision", "what": "decided",
        "id": "D-2", "title": "new rule", "stage": "S-1", "shown": True}, first
    zones: list[str] = [  # written in two zones, read in the reader's own
        add("2026-01-05T09:00", "S-1", "stage", "01-software-a", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "far away", "open", "S-1"),
        add("2026-01-05T09:02", "T-2", "task", "here", "open", "S-1"),
        ev("2026-01-05T18:00", "set", "T-1", status="running").replace(
            "+01:00", "+09:00"),
        ev("2026-01-05T12:00", "set", "T-2", status="running"),
    ]
    items, _, text = steps(zones, "work")
    assert [i for i, _ in items] == ["T-2", "T-1"], items
    for ts in ("2026-01-05T18:00+09:00", "2026-01-05T12:00+01:00"):
        at: datetime.datetime = datetime.datetime.fromisoformat(ts).astimezone()
        assert f"{at.day} {at:%b} {at:%H:%M} " in text, (ts, text)


def test_strip_on_and_next() -> None:
    with project() as (repo, rk):
        st: dict[str, Any] = built(repo)["strip"]
        assert (st["on"], st["next"]) == ({}, ""), st
        assert (st["work"], st["coming"]) == ({"items": [], "total": 0},) * 2, st
        assert "You were on" in story_text.render_text(built(repo))
        rk("add", "event", "the first thing", "--next", "do A")
        rk("add", "event", "the gaps in the trail", "--next", "approve the spec")
        rk("add", "event", "no next step")
        s: dict[str, Any] = built(repo)
        assert s["strip"]["next"] == "approve the spec", s["strip"]
        on: dict[str, Any] = s["strip"]["on"]
        assert set(on) == {"id", "title", "stage", "ts"}, on
        assert (on["id"], on["title"]) == ("E-2", "the gaps in the trail"), on
        text: str = story_text.render_text(s)
        assert "the gaps in the trail (E-2)" in text and "approve the spec" in text
        rk("drop", "E-2", "--note", "by mistake")
        assert built(repo)["strip"]["on"]["id"] == "E-1"
        task(rk, "to come")
        task(rk, "finished")
        rk("close", "T-2", "--note", "n", "--desc", "d")
        rk("add", "debt", "a debt", "--desc", "d")
        s = built(repo)
        assert [x["id"] for x in s["strip"]["coming"]["items"]] == ["T-1"], s["strip"]
        assert "T-1: to come" in story_text.render_text(s)


def steps(lines: list[str], name: str) -> tuple[list[tuple[str, str]], int, str]:
    """Of `work` or `coming` for a ledger of `lines`: ids and times, how many there are
    in all, and what the text says there."""
    label, end = {
        "work": ("You were on", "\n  Then "), "coming": ("Next", "\n  Needs you")
    }[name]
    s: dict[str, Any] = make(lines)
    of: dict[str, Any] = s["strip"][name]
    text: str = story_text.render_text(s).split(f"\n  {label}")[1].split(end)[0]
    return [(x["id"], x["ts"][5:16]) for x in of["items"]], of["total"], text


def test_needs_you() -> None:
    with project() as (repo, rk):
        decide(rk, "start")
        stage(rk, "software-a", "S-1", "D-1")
        task(rk, "read the texts", "--owner", "user")
        task(rk, "mine", "--owner", "lead")
        rk("add", "deferred", "an idea", "--owner", "user", "--desc", "d")
        rk("add", "debt", "outside", "--owner", "user", "--desc", "d")
        rk("add", "stage", "software-later", "--desc", "d")
        task(rk, "not yet", "--owner", "user", "--stage", "S-2")

        def needs() -> list[tuple[str, str]]:
            return [(x["id"], x["why"]) for x in built(repo)["strip"]["needs"]]

        mine: list[tuple[str, str]] = [
            ("T-1", "task for you, open"), ("DB-1", "debt for you, open")]
        assert needs() == mine, needs()
        assert built(repo)["strip"]["put_off"] == 1  # the user's idea, not forgotten
        result(rk, repo, "S-1", "It works (D-1)\n", "")
        assert needs() == mine, needs()  # not checked: nothing to sign off yet
        # another text: the same line twice in a second is dated a second later (D-656)
        result(rk, repo, "S-1", "It works well (D-1)\n", "supported\n")
        waits: tuple[str, str] = (
            "S-1", "its result is checked and waits for your sign-off")
        assert needs() == [*mine, waits], needs()
        rk("close", "T-1", "--note", "read", "--desc", "d")
        assert needs() == [mine[1], waits], needs()
        text: str = story_text.render_text(built(repo))
        assert "S-1" in text.split("Needs you")[1].split("\n\n")[0], text
        rk("supersede", "D-1", "otherwise", "--owner", "user", "--desc", "d",
           "--then", "nothing:said", "--because", "b")
        assert needs() == mine[1:], needs()  # a new check comes first


def chapter(s: dict[str, Any], sid: str) -> dict[str, Any]:
    c: dict[str, Any] = stage_of(s, sid)["chapter"]
    assert set(c) == {
        "why", "why_by", "why_from", "result", "checked", "unchecked", "again",
        "turns", "dropped", "open", "to_do", "proof", "unrecorded",
        "finished", "corrections"}, set(c)
    return c


def test_chapter_fields() -> None:
    with project() as (repo, rk):
        decide(rk, "start")
        stage(rk, "software-a", "S-1", "D-1")
        c: dict[str, Any] = chapter(built(repo), "S-1")
        assert (c["why"], c["why_by"], c["why_from"]) == (
            "we need software-a", "user", ["D-1"]), c
        assert (c["result"], c["checked"]) == ([], ""), c
        task(rk, "checked work")
        task(rk, "bare work")
        task(rk, "no use")
        decide(rk, "to carry out", then="later:the spec")
        rk("close", "T-1", "--note", "n", "--desc", "d", "--checked", "ran it")
        rk("close", "T-2", "--note", "n", "--desc", "d")
        rk("drop", "T-3", "--note", "no")
        rk("add", "debt", "left over", "--desc", "d")
        result(rk, repo, "S-1", "It parses (T-1, D-1)\nIt is fast (T-2)\n",
               "supported\ntoo strong: nobody measured it\n")
        c = chapter(built(repo), "S-1")
        assert c["result"] == [
            {"text": "It parses", "ids": ["T-1", "D-1"], "verdict": "supported"},
            {"text": "It is fast", "ids": ["T-2"],
             "verdict": "too strong: nobody measured it"}], c["result"]
        assert c["checked"] == "not checked", c  # not every sentence holds
        assert c["dropped"] == [{"id": "T-3", "title": "no use"}], c
        assert (c["open"], c["to_do"], c["proof"], c["unrecorded"]) == (
            1, 1, [1, 2], 0), c
        text: str = story_text.render_text(built(repo))
        assert "too strong: nobody measured it" in text, text
        rk("stage-result", "S-1", "--turns", "D-1,T-1")
        sign_off(rk, "S-1", "D-3", "--unchecked", "no time")
        rk("set", "S-1", "--correction", "it was not fast")
        s: dict[str, Any] = built(repo)
        c = chapter(s, "S-1")
        assert (c["checked"], c["unchecked"]) == ("not checked", "no time"), c
        assert c["turns"] == [
            {"id": "D-1", "title": "start", "how": ""},
            {"id": "T-1", "title": "checked work", "how": ""}], c["turns"]
        assert c["corrections"] == ["it was not fast"], c
        text = story_text.render_text(s)
        assert "not checked: no time" in text and "it was not fast" in text, text
        assert '"we need software-a" (D-1)' in text, text
        stage(rk, "software-b", "S-2", "D-1")
        result(rk, repo, "S-2", "Nothing came of it (D-1)\n", "supported\n")
        assert chapter(built(repo), "S-2")["checked"] == "yes"
        sign_off(rk, "S-2", "D-4")
        s = built(repo)
        c = chapter(s, "S-2")
        assert (c["checked"], c["unchecked"], c["again"]) == ("yes", "", []), c
        text = story_text.render_text(s)
        assert text.index("\nS-2 ") < text.index("\nS-1 "), "newest first"
        assert chapter(built(repo, stage="S-1"), "S-1")["why"], "one stage alone"


def row_of(t: dict[str, Any], did: str) -> dict[str, Any]:
    (one,) = [r for r in t["rows"] if r["decision"].get("id", "") == did]
    return one


def works(row: dict[str, Any]) -> list[tuple[str, str]]:
    return [(w["id"], w["via"]) for w in row["work"]]


def test_thread_gaps() -> None:
    """Each of the four words, and nothing for what is in order or from before."""
    with project() as (repo, rk):
        decide(rk, "start")
        stage(rk, "software-a", "S-1", "D-1")
        for k in range(1, 6):
            task(rk, f"work {k}")
        decide(rk, "carried out", then="T-1")
        decide(rk, "to do", then="T-2")
        decide(rk, "one part dropped", then="T-3,T-4")
        decide(rk, "goes on", then="later:the spec")
        for k in (1, 3):
            rk("close", f"T-{k}", "--note", "n", "--desc", "d", "--checked", "ran it")
        rk("drop", "T-4", "--note", "no")
        task(rk, "bare", "--link", "D-1")
        rk("close", "T-6", "--note", "n", "--desc", "d")
        t: dict[str, Any] = thread_of(repo, "S-1")
        assert t["stage"] == "S-1", t
        assert t["origin"] == [{"id": "D-1", "title": "start", "by": "user"}], t
        got: list[tuple[str, str, list[str]]] = [
            (r["decision"].get("id", ""), r["state"], r["gaps"]) for r in t["rows"]]
        assert got == [
            ("D-1", "nothing to do", ["not checked"]),
            ("D-2", "carried out", []),
            ("D-3", "to do", ["to do"]),
            ("D-4", "partly dropped", ["partly dropped"]),
            ("D-5", "to do", ["to do"]),
            ("", "", ["no reason"]),
        ], got
        assert works(row_of(t, "")) == [("T-5", "")], t["rows"]
        d2: dict[str, Any] = row_of(t, "D-2")
        assert d2 == {
            "decision": {"id": "D-2", "title": "carried out", "type": "decision",
                         "by": "user", "stage": "S-1"},
            "because": "why carried out", "then": "",
            "state": "carried out",
            "gaps": [], "work": [{
                "id": "T-1", "title": "work 1", "status": "done", "by": "lead",
                "commits": [], "files": 0, "proof": "ran it", "via": ""}]}, d2
        assert [row_of(t, x)["then"] for x in ("D-5", "D-1")] == ["the spec", "said"], t
        assert row_of(t, "D-1")["work"][0]["proof"] == "done, not checked", t
        rk("supersede", "D-3", "else", "--owner", "user", "--desc", "d", "--then",
           "T-2", "--because", "b")
        old: dict[str, Any] = row_of(thread_of(repo, "S-1"), "D-3")
        assert (old["state"], old["gaps"]) == ("superseded by D-6", []), old
        rk("drop", "T-5", "--note", "no")
        assert row_of(thread_of(repo, "S-1"), "")["gaps"] == [], "nobody's any more"
        task(rk, "after", "--link", "T-1")
        now: dict[str, Any] = thread_of(repo, "S-1")
        lines: str = "\n".join(story_text.render_thread(now))
        assert "through T-1" in lines and "without work" not in lines, lines
        now["silent"] = [{"id": "D-99", "title": "never done"}]
        assert "D-99" in "\n".join(story_text.render_thread(now)), now
        # a decision and a debt that were dropped are no reason, as in rk trail
        rk("add", "debt", "not needed", "--desc", "d")
        decide(rk, "wrong way")
        for k, i in enumerate(("DB-1", "D-7"), 8):
            task(rk, f"work {k}", "--link", i)
            rk("drop", i, "--note", "no")
        none: dict[str, Any] = row_of(thread_of(repo, "S-1"), "")
        assert {("T-8", ""), ("T-9", "")} <= {*works(none)}, none
        assert none["gaps"] == ["no reason"], none
        rk("add", "debt", "a fault", "--desc", "d")
        task(rk, "work 10", "--link", "DB-2")  # a debt is a reason
        assert works(row_of(thread_of(repo, "S-1"), "DB-2")) == [("T-10", "")]
        with index_of(repo) as con:
            state: Any = story_thread.trace.data.entries(con)
        bare: list[dict[str, str]] = story_thread.git.trail.gaps(
            repo, state, older=True)["no_reason"]
        assert {"T-8", "T-9"} <= {x["id"] for x in bare}, bare
    with fixture() as (repo, _con):  # an old ledger: a missing text is no gap
        t = thread_of(repo, "S-1")
        assert all(not r["gaps"] for r in t["rows"]), t["rows"]
        d1: dict[str, Any] = row_of(t, "D-1")
        assert (d1["because"], d1["state"]) == (
            "not recorded then", "superseded by D-3"), d1
        assert [w["proof"] for w in d1["work"]] == ["not recorded then", ""], d1
        said: list[str] = story_text.render_thread(t)  # once, not on every line
        assert "\n".join(said).count("not recorded then") == 1, said
        assert "the check of 1 finished task" in said[-1], said


def test_thread_says_where_a_commit_is() -> None:
    """On the base branch or the task's own one: no mark. Elsewhere in git: not on the
    base branch, with its date and subject. In no branch: not in git now."""
    with project() as (repo, rk):
        decide(rk, "start")
        for k in range(1, 6):
            task(rk, f"work {k}", "--link", "D-1")
        git(repo, "init", "-q", "-b", "main")
        on_main: str = commit(repo, "first\n\nTask: T-1")
        git(repo, "switch", "-q", "-c", "feature-x")
        feature: str = commit(repo, "on a feature branch")
        git(repo, "switch", "-q", "--detach", "main")
        rebased: str = commit(repo, "before the rebase")
        rk("close", "T-1", "--note", "n", "--desc", "d",
           "--commit", feature, "--commit", rebased)
        rk("close", "T-2", "--note", "n", "--desc", "d", "--commit", feature)
        git(repo, "switch", "-q", "-c", "t/T-3", "main")
        own: str = commit(repo, "its own branch\n\nTask: T-3")
        git(repo, "switch", "-q", "-c", "t/T-30-more")  # holds what t/T-3 holds
        other: str = commit(repo, "a neighbour's\n\nTask: T-3")
        git(repo, "switch", "-q", "-c", "gone", "main")
        commit(repo, "rewritten since")
        gone: str = git(repo, "rev-parse", "HEAD")[:12]  # as the entry has it
        rk("close", "T-4", "--note", "n", "--desc", "d", "--commit", gone)
        git(repo, "switch", "-q", "main")
        git(repo, "branch", "-q", "-D", "gone")  # git still has the object for a while

        def marks(t: dict[str, Any]) -> list[dict[str, str]]:
            return [  # two commits of one second have no order
                {c["short"]: c["mark"] for c in w["commits"]}
                for w in row_of(t, "D-1")["work"]
            ]

        t: dict[str, Any] = thread_of(repo, "")
        assert t["why"], "no trail here: nobody looked for commits without a task"
        off: str = "not on main"
        assert marks(t) == [
            {on_main: "", feature: off}, {feature: off}, {own: "", other: off},
            {gone: "not in git now"}, {}], marks(t)
        # T-1 has others, so the one that a rebase replaced is left out
        assert rebased not in str(t), rebased
        c: dict[str, str] = row_of(t, "D-1")["work"][1]["commits"][0]
        assert c["subject"] == "on a feature branch" and c["date"], c
        lost: dict[str, str] = row_of(t, "D-1")["work"][3]["commits"][0]
        assert (lost["subject"], lost["date"]) == ("", ""), lost
        text: str = "\n".join(story_text.render_thread(t))
        assert f"{feature} not on main" in text and f"{gone} not in git now" in text
        # a base branch of another name, and one that is not there
        (repo / "pm" / "config.json").write_text('{"base": "feature-x"}')
        t = thread_of(repo, "")
        assert marks(t)[1] == {feature: ""}, marks(t)
        (repo / "pm" / "config.json").write_text('{"base": "trunk"}')
        t = thread_of(repo, "")
        assert marks(t)[1] == {feature: "not on trunk"}, marks(t)


def test_every_finished_entry_is_counted() -> None:
    """Debts, deferred entries and own types that ended finished stand in the chapter's
    count, and in the thread as a row or in the list at its end."""
    t: str = "2026-01-05T09:"
    lines: list[str] = [
        add(t + "00", "S-1", "stage", "a", "open", ""),
        add(t + "01", "DB-1", "debt", "the reason of T-1", "done", "S-1", checked="x"),
        add(t + "02", "T-1", "task", "its work", "done", "S-1", links=["DB-1"],
            checked="ran it"),
        add(t + "03", "DB-2", "debt", "named by D-1", "done", "S-1", checked=""),
        add(t + "04", "D-1", "decision", "repair it", "done", "S-1", then="DB-2",
            because="b"),
        add(t + "05", "DB-3", "debt", "repaired on the way", "done", "S-1"),
        add(t + "06", "DB-4", "debt", "still open", "open", "S-1"),
        add(t + "07", "DB-5", "debt", "not needed", "dropped", "S-1"),
        add(t + "08", "DF-1", "deferred", "came after all", "done", "S-1"),
        add(t + "09", "H-1", "claim", "it is faster", "done", "S-1"),
        add(t + "10", "E-1", "event", "it was said", "done", "S-1"),
        add(t + "11", "D-2", "decision", "said only", "done", "S-1"),
        add(t + "12", "DB-6", "debt", "elsewhere", "done", ""),
        add(t + "13", "S-2", "stage", "b", "open", ""),
        add(t + "14", "DF-2", "deferred", "came first", "done", "S-2"),
        add(t + "15", "DB-7", "debt", "no task beside it", "done", "S-2"),
    ]
    with fixture(lines) as (repo, con):
        s: dict[str, Any] = story_mod.build(con)
        th: dict[str, Any] = thread_of(repo, "S-1")
        out: dict[str, Any] = thread_of(repo, "")
    c: dict[str, Any] = chapter(s, "S-1")
    assert c["finished"] == {"debt": 3, "deferred": 1, "claim": 1}, c["finished"]
    assert c["proof"] == [1, 1], "the tasks stand in `proof`"
    assert th["rest"] == [
        {"id": "DB-3", "title": "repaired on the way", "type": "debt"},
        {"id": "DF-1", "title": "came after all", "type": "deferred"},
        {"id": "H-1", "title": "it is faster", "type": "claim"}], th["rest"]
    assert [x["id"] for x in out["rest"]] == ["DB-6"], out["rest"]
    text: str = story_text.render_text(s)
    assert ("1 task, 3 debts, 1 deferred entry and 1 claim entry finished, "
            "1 of 1 task checked") in " ".join(text.split()), text
    assert "1 debt and 1 deferred entry finished\n" in text.split("\nS-2 ")[1], text
    said: str = "\n".join(story_text.render_thread(th))
    assert ("1 debt, 1 deferred entry and 1 claim entry finished, in no line above: "
            "DB-3, DF-1, H-1") in said, said
    many: list[str] = [add(t + "00", "S-1", "stage", "a", "open", "")] + [
        add(t + "01", f"{p}-{k}", typ, "x", "done", "S-1")
        for p, typ, n in (("T", "task", 4), ("DB", "debt", 25))
        for k in range(1, n + 1)]
    with fixture(many) as (repo, con):
        text = story_text.render_text(story_mod.build(con))
        said = "\n".join(story_text.render_thread(thread_of(repo, "S-1")))
    assert "4 tasks and 25 debts finished, no check recorded for the tasks\n" in text
    assert "25 debts finished, in no line above: DB-1, " in said, said
    assert "DB-10 +15" in said and "DB-11" not in said, said


def every_part(repo: Path, rk: Callable[..., str]) -> None:
    """A project with something in every part of the overview."""
    decide(rk, "start")
    stage(rk, "software-a", "S-1", "D-1")
    task(rk, "read me", "--owner", "user")
    task(rk, "carry it out")
    decide(rk, "do it", then="T-2")
    rk("close", "T-2", "--note", "n", "--desc", "d")
    rk("set", "T-2", "--milestone", "1.0")
    rk("close", "T-1", "--note", "n", "--desc", "d")
    rk("add", "debt", "left over", "--desc", "d")
    result(rk, repo, "S-1", "It works (T-2, D-2)\n", "supported\n")
    sign_off(rk, "S-1", "D-3")
    rk("supersede", "D-2", "do it well", "--owner", "user", "--desc", "d", "--then",
       "later:next month", "--because", "b")
    stage(rk, "software-b", "S-2", "D-4")
    task(rk, "nobody asked")
    task(rk, "for you", "--owner", "user")
    decide(rk, "said only")
    rk("add", "event", "the overview", "--next", "look at it")
    rk("add", "event", "a new laptop", "--pin")


def test_overview_escapes_hostile_strings() -> None:
    evil: str = '"><img src=x onerror=alert(1)>'
    with project() as (repo, rk):
        decide(rk, evil)
        goal: str = "a ledger that can be read in one page"
        rk("add", "stage", "software-a", "--desc", goal)
        rk("stage-open", "S-1", "--why", evil, "--why-by", "agent", "--from", "D-1")
        decide(rk, "spec in UTF-8 approved")
        task(rk, evil, "--owner", "user")
        rk("add", "event", evil, "--next", evil)
        result(rk, repo, "S-1", f"{evil} (D-1)\n", f"wrong: {evil}\n")
        rk("set", "S-1", "--correction", evil)
        rk("drop", "T-1", "--note", evil)
        s: dict[str, Any] = built(repo)
    page: str = story_page.render_html(s)
    assert "<img" not in page and "&lt;img" in page, page
    assert "written by the agent" in page, page
    assert goal in page and "spec in UTF-8 approved" in page, page
    assert '"rk show D-2"' in page and '"rk show UTF-8"' not in page, "no entry"


def test_trace_commit() -> None:
    """`rk trace <commit>`: by the ledger, by its line, none; a hash that git does not
    know is an error like an unknown id; a file named like a hash is a path."""
    with project() as (repo, rk):
        git(repo, "init", "-q", "-b", "main")
        (repo / "pm" / "config.json").write_text(
            '{"trail_since": "2026-01-01T00:00:00+01:00"}')
        decide(rk, "start")
        task(rk, "by its line", "--link", "D-1")
        task(rk, "by the ledger")
        line: str = commit(repo, "the subject\n\nTask: T-1")
        held: str = commit(repo, "settled later")
        rk("set", "T-2", "--commit", held)
        free: str = commit(repo, "a typo\n\nTask: none")
        gap: str = commit(repo, "who knows")
        wrong: str = commit(repo, "a slip\n\nTask: T-99")
        both: str = commit(repo, "two of them\n\nTask: T-1, T-2")

        def said(root: str, *more: str) -> str:
            out: io.StringIO = io.StringIO()
            with contextlib.redirect_stdout(out):
                assert story.main(
                    ["trace", root, "--repo", str(repo), *more]) == 0, root
            return out.getvalue()

        day: str = git(repo, "log", "-1", "--format=%ad", "--date=short")
        first: list[str] = said(line).splitlines()
        assert first[0] == f"commit {line} {day} the subject", first
        assert first[1].startswith("T-1 task open"), first
        assert any(x.startswith("    D-1 decision") for x in first), first
        assert f"  commit {line}" in first, "the commit came of the open task"
        full: str = git(repo, "rev-parse", line)
        assert said(full) == said(line), "the whole hash, the same answer"
        assert said(held).splitlines()[1].startswith("T-2 task open"), said(held)
        assert "no task needed" in said(free) and "--settle" not in said(free)
        assert f"no task named: rk trail --settle {gap}=T-<n>|none" in said(gap)
        assert "T-99 is not in the ledger" in said(wrong), said(wrong)
        assert "T-1 task" in said(both) and "T-2 task" in said(both), said(both)
        data: dict[str, Any] = json.loads(said(line, "--json"))
        assert (data["kind"], data["root"]) == ("commit", line), data
        assert [x["root"] for x in data["entries"]] == ["T-1"], data
        with index_of(repo) as con:
            old: dict[str, Any] = trace_mod.trace(con, line)
        assert old["kind"] == "path", "without the repo there is no git to ask"
        err: io.StringIO = io.StringIO()
        with contextlib.redirect_stderr(err):
            assert story.main(["trace", "deadbeef1", "--repo", str(repo)]) == 1
        assert "no commit or file deadbeef1" in err.getvalue(), err.getvalue()
        for word in ("abc12", "t-1"):  # too short for a commit, a mistyped id
            typo: io.StringIO = io.StringIO()
            with contextlib.redirect_stderr(typo):
                assert story.main(["trace", word, "--repo", str(repo)]) == 1, word
            assert f"no entry or file {word}" in typo.getvalue(), typo.getvalue()
        (repo / "lonely.txt").write_text("x")
        assert "no entry names this path" in said("lonely.txt")
        (repo / gap).write_text("x")  # a file named like that commit
        rk("set", "T-2", "--ref", gap)
        assert "NAMED BY  T-2" in said(gap), said(gap)


def test_story_runs_no_git() -> None:
    """The page and the text load without git; a thread asks it."""
    real: Callable[..., Any] = git_call_mod._git_run
    asked: list[object] = []

    def spy(
        *a: object, **kw: object
    ) -> subprocess.CompletedProcess[bytes] | None:
        asked.append(a)
        return real(*a, **kw)

    with project() as (repo, rk):
        with contextlib.redirect_stdout(io.StringIO()):  # a project with nothing yet
            for form in ("text", "json", "html"):
                assert story.main(["--repo", str(repo), "--format", form]) == 0
        every_part(repo, rk)
        git(repo, "init", "-q", "-b", "main")
        out: io.StringIO = io.StringIO()
        git_call_mod._git_run = spy
        try:
            with contextlib.redirect_stdout(out):
                for form in ("text", "json", "html"):
                    assert story.main(["--repo", str(repo), "--format", form]) == 0
                assert asked == [], asked
                assert story.main(["--repo", str(repo), "--stage", "S-1"]) == 0
            assert asked, "control: the thread asks git"
        finally:
            git_call_mod._git_run = real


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
    sys.exit(main())
