#!/usr/bin/env python3
"""Tests for ledger/story (rk story). Run: python3 -I test_story.py (PASS/FAIL per test).

The story reads the derived index (search/index.py), so every test builds a temp repo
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


story: ModuleType = load("ledger.story.story", "ledger/story/story.py")
story_data: ModuleType = load("ledger.story.data", "ledger/story/data.py")
story_overview: ModuleType = load("ledger.story.overview", "ledger/story/overview.py")
story_page: ModuleType = load("ledger.story.page", "ledger/story/page.py")
story_text: ModuleType = load("ledger.story.text", "ledger/story/text.py")
story_thread: ModuleType = load("ledger.story.thread", "ledger/story/thread.py")
trace_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.story.trace"
)
ledger_git: ModuleType = load("ledger.git.reading", "ledger/git/reading.py")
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
for _var in ledger_git.GIT_LOCAL_ENV:  # run inside a git hook
    os.environ.pop(_var, None)
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull  # no git setting of this computer
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"

SID: str = "aaaaaaaa-1111-2222-3333-444444444444"
SID2: str = "bbbbbbbb-1111-2222-3333-444444444444"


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


def mk_repo(tmp: Path, lines: list[str]) -> Path:
    repo: Path = tmp / "repo"
    (repo / "pm").mkdir(parents=True)
    (repo / "pm" / "ledger.jsonl").write_text("".join(ln + "\n" for ln in lines))
    return repo


@contextlib.contextmanager
def fixture(lines: list[str] | None = None) -> Iterator[tuple[Path, Any]]:
    """A temp repo and an open index on it (RK_INDEX_DIR in the temp dir)."""
    with tmpdir() as tmp, env(RK_INDEX_DIR=str(tmp / "idx")):
        repo: Path = mk_repo(tmp, ledger_lines() if lines is None else lines)
        rkindex: ModuleType = load("ledger.search.index", "ledger/search/index.py")
        con: Any = rkindex.open_index(repo)
        try:
            yield repo, con
        finally:
            con.close()


def make(
    lines: list[str] | None = None, stage: str = "", since: str = ""
) -> dict[str, Any]:
    """data.build over a temp repo made from `lines` (the standard fixture)."""
    with fixture(lines) as (_repo, con):
        return story_data.build(con, stage, since)


def stage_of(s: dict[str, Any], sid: str) -> dict[str, Any]:
    (one,) = [x for x in s["stages"] if x["id"] == sid]
    return one


def test_build_shape() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    json.dumps(s)
    assert [x["id"] for x in s["stages"]] == ["S-1", "S-2", "S-3", "S-4"]
    p: dict[str, Any] = s["project"]
    assert p["entries"] == 15 and p["stages"] == 4, p  # every entry, stages incl.
    assert (p["first"], p["last"]) == ("2026-01-05", "2026-03-05"), p
    assert p["sessions"] == 2, p
    s1: dict[str, Any] = stage_of(s, "S-1")
    assert s1["title"] == "01-software-core" and s1["status"] == "done", s1
    assert (s1["from"], s1["to"]) == ("2026-01-05", "2026-01-20"), s1
    assert s1["entries"] == 5 and s1["by_type"] == {"D": 2, "T": 2, "DB": 1}, s1
    assert list(s1["by_type"]) == ["D", "T", "DB"], s1  # count, then prefix
    assert s1["open"] is False and s1["claim"] == "", s1
    # the desc is too thin to be a goal; no spec approval; the first user decision
    # is data only (`first_decision`), never printed under `goal:`
    assert s1["goal"] == "" and s1["spec"] == {}, s1
    assert s1["first_decision"] == {"id": "D-1", "title": "use plain text files"}, s1
    assert s1["reason"] == "all shipped", s1
    assert s1["active_days"] == 5, s1  # 01-05 .. 01-08 and 01-20
    s4: dict[str, Any] = stage_of(s, "S-4")
    assert (s4["status"], s4["from"], s4["to"], s4["entries"]) == (
        "planned", "", "", 0), s4
    u: dict[str, Any] = s["unstaged"]
    assert (u["entries"], u["by_type"]) == (1, {"DF": 1}), u
    assert [x["id"] for x in u["items"]] == ["DF-1"], u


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


def test_an_event_is_no_decision() -> None:  # D-641: rk set --type keeps the id
    s1: dict[str, Any] = stage_of(make([
        *ledger_lines(),
        ev("2026-03-06T09:00", "set", "D-1", type="event"),
        ev("2026-03-06T09:00", "set", "D-2", type="event"),
        add("2026-03-06T09:01", "E-1", "event", "we use tabs", "done", "S-1",
            owner="user"),
        ev("2026-03-06T09:02", "set", "E-1", type="decision"),
        add("2026-03-06T09:03", "E-2", "event", "compact first", "done", "S-1"),
    ]), "S-1")
    assert s1["by_type"] == {"E": 3, "T": 2, "D": 1, "DB": 1}, s1
    assert s1["decided_total"] == 1, s1
    assert [x["id"] for x in s1["decided"]] == ["E-1"], s1


def test_counts_go_by_type_not_by_id() -> None:
    """Both counts (a stage, the entries without one) of a project whose own type
    uses the prefix E: a D-n that became an event counts with its events (EV)."""
    lines: list[str] = [
        *ledger_lines(),
        add("2026-03-06T09:00", "E-1", "exam", "algebra", "open", "S-1"),
        add("2026-03-06T09:01", "EV-1", "event", "compact first", "done", "S-1"),
        ev("2026-03-06T09:02", "set", "D-2", type="event"),
        add("2026-03-06T09:03", "E-2", "exam", "physics", "open", ""),
        add("2026-03-06T09:04", "D-5", "decision", "start", "done", ""),
        ev("2026-03-06T09:05", "set", "D-5", type="event"),
    ]
    with fixture(lines) as (repo, con):
        (repo / "pm" / "kinds").mkdir()
        kind: Path = repo / "pm" / "kinds" / "k.md"
        kind.write_text("<!-- rk:type exam E -->\n")
        s: dict[str, Any] = story_data.build(con)
        assert stage_of(s, "S-1")["by_type"] == {
            "EV": 2, "T": 2, "D": 1, "DB": 1, "E": 1}, s
        assert s["unstaged"]["by_type"] == {"DF": 1, "E": 1, "EV": 1}, s
        # a broken kind file costs the story nothing: rk's own prefixes
        kind.write_text("<!-- rk:type Bad -->\n")
        assert stage_of(story_data.build(con), "S-1")["by_type"]["D"] == 1


def test_stage_digest() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    s1: dict[str, Any] = stage_of(s, "S-1")
    # ranked by citations, then newest: D-1 is cited twice (and later replaced)
    assert [d["id"] for d in s1["decided"]] == ["D-1", "D-2"], s1["decided"]
    d1: dict[str, Any] = s1["decided"][0]
    assert (d1["owner"], d1["cites"], d1["replaced_by"]) == ("user", 2, "D-3"), d1
    assert d1["title"] == "use plain text files", d1
    assert s1["decided_total"] == 2, s1
    assert s1["made"] == {"done": 1, "dropped": 1, "open": 0}, s1["made"]
    assert [x["id"] for x in s1["left_open"]] == ["DB-1"], s1["left_open"]
    assert s1["left_open_total"] == 1, s1
    assert s1["files"] == [], s1["files"]  # one new file: says nothing to a human
    assert s1["files_more"] == 0 and s1["files_coverage"] == [1, 1], s1
    s2: dict[str, Any] = stage_of(s, "S-2")
    assert s2["replaced"] == [{"old": "D-1", "new": "D-3"}], s2["replaced"]
    assert s2["replaced_total"] == 1, s2
    # only the file that was changed (both added to and cut), not the new b.py
    assert s2["files"] == [{"path": "src/a.py", "add": 10, "del": 3}], s2["files"]
    assert s2["sessions"] == ["aaaaaaaa", "bbbbbbbb"], s2["sessions"]


def test_now_block() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    now: dict[str, Any] = s["now"]
    (open_stage,) = now["stages"]
    assert open_stage["id"] == "S-3" and open_stage["claim"] == SID, open_stage
    assert open_stage["claim8"] == "aaaaaaaa", open_stage
    assert open_stage["since"] == "2026-03-02", open_stage
    assert [r["id"] for r in open_stage["running"]] == ["T-4"], open_stage
    assert open_stage["running"][0]["owner"] == "arch", open_stage
    assert [r["id"] for r in open_stage["needs_you"]] == ["T-5"], open_stage
    assert [x["id"] for x in now["planned"]] == ["S-4"], now["planned"]
    s3: dict[str, Any] = stage_of(s, "S-3")
    assert s3["open"] is True and s3["claim8"] == "aaaaaaaa", s3
    assert s3["to"] == "", s3


def test_now_says_how_many_more_run_outside_an_open_stage() -> None:
    """The list is cut at RUNNING_MAX; text and page say how many it leaves out, and
    nothing when it leaves out none."""
    most: int = story_data.RUNNING_MAX
    for extra in (0, 2):
        s: dict[str, Any] = make([
            *ledger_lines(),
            *(add(f"2026-03-06T09:{n:02d}", f"T-{n}", "task", f"loose {n}", "running", "")
              for n in range(10, 10 + most + extra)),
        ])
        text: str = story_text.render_text(s, full=True)
        page: str = story_page.render_html(s)
        assert text.count("(stage -)") == most, text
        assert ("(+2 more running outside an open stage)" in text) == bool(extra), text
        card: str = page.split("Running outside an open stage")[1].split("</div>")[0]
        assert ("+2 more: <code>rk list --status running</code>" in card) == bool(
            extra
        ), card


def test_stage_and_since_filters() -> None:
    with fixture() as (_repo, con):
        one: dict[str, Any] = story_data.build(con, stage="S-2")
        none: dict[str, Any] = story_data.build(con, stage="S-99")
        late: dict[str, Any] = story_data.build(con, since="2026-03-01")
        mid: dict[str, Any] = story_data.build(con, since="2026-02-10")
    assert [x["id"] for x in one["stages"]] == ["S-2"], one["stages"]
    assert none["stages"] == [], none["stages"]
    # an open or planned stage stays; a closed one needs activity on or after
    assert [x["id"] for x in late["stages"]] == ["S-3", "S-4"], late["stages"]
    assert [x["id"] for x in mid["stages"]] == ["S-2", "S-3", "S-4"], mid["stages"]


def test_a_named_stage_is_there_whatever_since_says() -> None:
    with fixture() as (_repo, con):
        old: dict[str, Any] = story_data.build(con, stage="S-1", since="2026-03-01")
        none: dict[str, Any] = story_data.build(con, stage="S-99", since="2026-03-01")
    assert [x["id"] for x in old["stages"]] == ["S-1"], old["stages"]
    assert none["stages"] == [], none["stages"]


def test_text_first_lines_frozen() -> None:  # R21
    with fixture() as (_repo, con):
        text: str = story_text.render_text(story_data.build(con), full=True)
    lines: list[str] = text.splitlines()
    firsts: list[str] = [ln for ln in lines if re.match(r"S-\d+ \S+ \(", ln)]
    assert firsts == [
        "S-1 01-software-core (2026-01-05 .. 2026-01-20, done) "
        "5 entries: 2 D, 2 T, 1 DB",
        "S-2 02-software-api (2026-02-01 .. 2026-02-10, done) 2 entries: 1 D, 1 T",
        "S-3 03-software-viewer (2026-03-02 .., open, claimed aaaaaaaa) "
        "3 entries: 2 T, 1 D",
        "S-4 software-later (planned)",
    ], firsts
    assert all(len(ln) <= 160 for ln in lines), max(lines, key=len)
    assert "outside a stage: 1 entry" in text and "unstaged" not in text, text
    assert "rk show" in text, text  # how to read an entry


def test_text_indented_lines() -> None:
    with fixture() as (_repo, con):
        text: str = story_text.render_text(story_data.build(con), full=True)
    lines: list[str] = text.splitlines()
    first: str = "S-1 01-software-core ("  # the block, not the chapter above it
    i: int = [n for n, ln in enumerate(lines) if ln.startswith(first)][0]
    block: list[str] = []
    for ln in lines[i + 1:]:
        if not ln.startswith(" "):
            break
        block.append(ln)
    joined: str = "\n".join(block)
    assert "D-1 user: use plain text files" in joined, joined
    assert "2 cites" in joined and "replaced by D-3" in joined, joined
    assert "DB-1" in joined and "no retry on failure" in joined, joined
    assert "files:" not in joined, joined  # the only file is a new one
    assert "goal:" not in joined and "spec:" not in joined, joined  # no real source
    assert "ended: all shipped" in joined, joined
    assert "D-1 user: use plain text files [2 cites" in joined, joined


def test_text_folds_old_stages() -> None:
    """Many stages: every first line stays, detail only for the newest ones."""
    lines: list[str] = []
    for n in range(1, 31):
        day: str = f"2026-{(n - 1) // 28 + 1:02d}-{(n - 1) % 28 + 1:02d}"
        lines += [
            add(f"{day}T09:00", f"S-{n}", "stage", f"{n:02d}-software-x{n}",
                "open", ""),
            add(f"{day}T09:10", f"T-{n}", "task", f"task {n}", "done", f"S-{n}"),
            add(f"{day}T09:20", f"D-{n}", "decision", f"decision {n}", "done",
                f"S-{n}", owner="user"),
            ev(f"{day}T17:00", "set", f"S-{n}", status="done"),
        ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
        text: str = story_text.render_text(s)
    assert len(s["stages"]) == 30
    firsts: list[str] = [ln for ln in text.splitlines() if re.match(r"S-\d+ ", ln)]
    assert len(firsts) == 30, firsts
    assert len(text.splitlines()) < 30 * 4, len(text.splitlines())  # folded
    full: int = len(story_text.render_text(s, full=True).splitlines())
    assert full > len(text.splitlines()), (full, len(text.splitlines()))


def test_json_is_one_line_and_matches_build() -> None:
    with fixture() as (repo, con):
        built: dict[str, Any] = story_data.build(con)
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc: int = story.main(["--repo", str(repo), "--format", "json"])
    assert rc == 0
    raw: str = out.getvalue()
    assert raw.count("\n") == 1 and raw.endswith("\n"), raw[:80]
    got: dict[str, Any] = json.loads(raw)
    assert set(got) >= {"stages", "now", "project", "unstaged"}, set(got)
    assert got == json.loads(json.dumps(built))


def test_main_text_and_errors() -> None:
    with fixture() as (repo, _con):
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc: int = story.main(["--repo", str(repo), "--stage", "S-2"])
        assert rc == 0 and out.getvalue().startswith("S-2 "), out.getvalue()
        assert "S-1 " not in out.getvalue(), out.getvalue()
        err: io.StringIO = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            rc = story.main(["--repo", str(repo), "--stage", "S-99"])
        assert rc == 1 and "S-99" in err.getvalue(), err.getvalue()
        with contextlib.redirect_stderr(err):
            try:
                story.main(["--repo", str(repo), "--since", "yesterday"])
                raise AssertionError("a bad --since is refused")
            except SystemExit as e:
                assert e.code == 2, e.code
        with contextlib.redirect_stderr(err):
            rc = story.main(["--repo", str(repo / "nope")])
        assert rc == 1, rc


def test_html_page() -> None:
    with fixture() as (_repo, con):
        page: str = story_page.render_html(story_data.build(con))
    assert page.startswith("<!doctype html>"), page[:40]
    assert "http://" not in page and "https://" not in page, "external URL"
    assert "<script src" not in page and "<link " not in page
    for day in ("2026-01-05", "2026-01-20", "2026-03-02"):
        assert day in page, day  # dates in full
    for eid in ("S-1", "S-3", "D-1", "D-3", "T-4", "T-5", "DB-1", "DF-1"):
        assert eid in page, eid
    assert "rk show" in page, "how to find an entry"
    assert "aaaaaaaa" in page, "who claims the open stage"
    # every ledger string is escaped
    assert "decide the &lt;layout&gt; &amp; more" in page, "escaped title"
    assert "<layout>" not in page, "raw title"
    assert page.index('id="now"') < page.index('id="stage-S-2"'), "now comes first"
    assert page.index('id="stage-S-2"') < page.index('id="stage-S-1"'), "newest first"
    assert page.index('id="now"') < page.index("aaaaaaaa"), "claim in the now block"


def test_dropped_stage_and_month_order() -> None:
    """A stage dropped without entries still says why (text, page); the page
    lists months newest first even when a later stage closed in an older month."""
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-a", "open", ""),
        add("2026-01-05T09:10", "T-1", "task", "a task", "done", "S-1"),
        ev("2026-03-20T17:00", "set", "S-1", status="done"),
        add("2026-01-06T09:00", "S-2", "stage", "software-b", "planned", ""),
        ev("2026-02-10T09:00", "set", "S-2", status="dropped",
           reason="merged into S-1 (D-1)"),
        add("2026-02-11T09:00", "S-3", "stage", "03-software-c", "open", ""),
        add("2026-02-11T09:10", "T-2", "task", "other", "done", "S-3"),
        ev("2026-02-12T17:00", "set", "S-3", status="done"),
    ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    s2: dict[str, Any] = stage_of(s, "S-2")
    assert (s2["status"], s2["entries"], s2["reason"]) == (
        "dropped", 0, "merged into S-1 (D-1)"), s2
    text: str = story_text.render_text(s, full=True)
    assert "  ended: merged into S-1 (D-1)" in text, text
    page: str = story_page.render_html(s)
    assert "merged into S-1 (D-1)" in page, "why it was dropped"
    order: list[int] = [page.index(f'id="stage-S-{k}"') for k in (1, 3, 2)]
    assert order == sorted(order), order  # 2026-03 (S-1), then 2026-02: S-3, S-2
    assert page.index("<h3>2026-03</h3>") < page.index("<h3>2026-02</h3>")


def test_html_escapes_hostile_strings() -> None:
    evil: str = '"><img src=x onerror=alert(1)>'
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", "",
            desc=evil),
        add("2026-01-05T09:10", "D-1", "decision", evil, "done", "S-1",
            owner=evil, desc=evil),
        add("2026-01-05T09:20", "T-1", "task", evil, "open", "S-1", owner=evil,
            desc="d"),
        ev("2026-01-05T09:30", "set", "T-1", status="running", note=evil),
        ev("2026-01-05T09:40", "set", "S-1", reason=evil),
    ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    page: str = story_page.render_html(s)
    assert "<img" not in page, "unescaped markup"
    assert "&lt;img" in page, "escaped markup"


def test_html_size_scales_with_stages_not_entries() -> None:
    """600 entries and ten times that: the page stays readable (folded)."""
    def many(n_stages: int, per: int) -> list[str]:
        out: list[str] = []
        n: int = 0
        for k in range(1, n_stages + 1):
            day: str = f"2026-{(k - 1) // 28 + 1:02d}-{(k - 1) % 28 + 1:02d}"
            out.append(add(f"{day}T08:00", f"S-{k}", "stage",
                           f"{k:02d}-software-s{k}", "open", ""))
            for _ in range(per):
                n += 1
                typ, pre = (("decision", "D") if n % 3 == 0 else ("task", "T"))
                out.append(add(f"{day}T09:00", f"{pre}-{n}", typ, f"entry {n}",
                               "done" if n % 5 else "open", f"S-{k}",
                               owner="user" if n % 2 else "lead"))
            out.append(ev(f"{day}T17:00", "set", f"S-{k}", status="done"))
        return out

    def count(_frame: FrameType, event: str, _arg: object) -> None:
        if event in ("call", "c_call"):
            calls[-1] += 1

    sizes: list[int] = []
    calls: list[int] = []  # function calls: the work done, the same on any machine
    for n_stages, per in ((6, 100), (12, 500)):  # 600 and 6000 entries
        with fixture(many(n_stages, per)) as (_repo, con):
            calls.append(0)
            sys.setprofile(count)
            try:
                s: dict[str, Any] = story_data.build(con)
                page: str = story_page.render_html(s)
            finally:
                sys.setprofile(None)
        assert s["project"]["entries"] >= n_stages * per, s["project"]
        for k in range(1, n_stages + 1):
            assert f'id="stage-S-{k}"' in page, f"stage S-{k}"
        sizes.append(len(page))
    assert sizes[1] < 150_000, sizes  # 6000 entries, 12 stages
    assert sizes[1] < sizes[0] * 5, sizes  # capped lists: not linear in entries
    # ten times the entries: about 9 times the calls; each entry against each: 100
    assert calls[1] < calls[0] * 20, calls


def test_build_does_not_touch_the_ledger() -> None:
    with fixture() as (repo, con):
        path: Path = repo / "pm" / "ledger.jsonl"
        before: str = hashlib.sha256(path.read_bytes()).hexdigest()
        story_page.render_html(story_data.build(con))
        story_text.render_text(story_data.build(con))
        after: str = hashlib.sha256(path.read_bytes()).hexdigest()
    assert before == after
    assert not (repo / "pm" / "STATUS.md").exists()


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
        s: dict[str, Any] = story_data.build(con)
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
    full: str = story_text.render_text(s, full=True)
    block: str = full.split("S-2 02-software-api (")[1].split("\nS-")[0]
    assert "  released: 0.2.9" in block, block


def test_release_date_is_the_entrys_own() -> None:
    """A milestone is usually marked after the fact: the release is dated when
    the entry reached its final status (done, or its add for a decision added
    done), not when `set --milestone` ran; `since` follows from that date."""
    lines: list[str] = [
        add("2026-01-01T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-01T10:00", "T-1", "task", "first build", "open", "S-1"),
        ev("2026-01-01T11:00", "set", "T-1", status="running"),
        ev("2026-01-01T12:00", "set", "T-1", status="done"),  # done on day 1
        add("2026-01-03T10:00", "D-1", "decision", "release 2 was a go", "done",
            "S-1", owner="user"),  # a decision: its add
        add("2026-01-04T10:00", "T-2", "task", "after both", "done", "S-1"),
        ev("2026-01-05T09:00", "set", "T-1", milestone="1.0"),  # marked on day 5
        ev("2026-01-05T09:01", "set", "D-1", milestone="2.0"),
        ev("2026-01-05T09:02", "set", "T-1", note="touched again"),  # no status
        add("2026-01-06T10:00", "T-3", "task", "unreleased", "done", "S-1"),
    ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    assert [(r["name"], r["date"], r["id"]) for r in s["releases"]] == [
        ("2.0", "2026-01-03", "D-1"), ("1.0", "2026-01-01", "T-1"),
    ], s["releases"]
    # after the newest release (2.0, the line of D-1's add): T-2 and T-3 went done
    assert s["since_release"] == {"name": "2.0", "done": 2, "decisions": 0}, s
    text: str = story_text.render_text(s)
    assert "releases: 2.0 2026-01-03 (D-1) | 1.0 2026-01-01 (T-1); since 2.0: " in (
        text), text
    # the stage's only status event is its add: that is its date
    odd: list[str] = [
        add("2026-02-01T09:00", "S-1", "stage", "01-software-x", "open", ""),
        ev("2026-02-09T09:00", "set", "S-1", milestone="3.0"),
    ]
    with fixture(odd) as (_repo, con):
        s2: dict[str, Any] = story_data.build(con)
    assert s2["releases"][0]["date"] == "2026-02-01", s2["releases"]


def test_no_release_marked() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    assert s["releases"] == [] and s["since_release"] == {}, s["releases"]
    line: str = releases_line(story_text.render_text(s))
    assert line == "releases: none marked (rk set <ID> --milestone <name>)", line
    page: str = story_page.render_html(s)
    assert 'id="releases"' in page and "No release marked" in page, page[:300]


def test_releases_line_cap_and_duplicates() -> None:
    """At most four in the line, then `+n: rk story --all` (all with --all); one
    record per name, the earliest entry; a non-string milestone is no release."""
    lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "")]
    for k in range(1, 7):
        lines += [
            add(f"2026-01-0{k}T10:00", f"T-{k}", "task", f"task {k}", "done", "S-1"),
            ev(f"2026-01-0{k}T11:00", "set", f"T-{k}", milestone=f"0.{k}.0"),
        ]
    lines += [
        add("2026-01-07T10:00", "T-7", "task", "again", "done", "S-1"),
        ev("2026-01-07T11:00", "set", "T-7", milestone="0.1.0"),  # same name as T-1
        add("2026-01-07T12:00", "T-8", "task", "no", "done", "S-1"),
        ev("2026-01-07T12:01", "set", "T-8", milestone=True),  # a boolean: no name
    ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    assert [r["name"] for r in s["releases"]] == [
        "0.6.0", "0.5.0", "0.4.0", "0.3.0", "0.2.0", "0.1.0"], s["releases"]
    assert [r["id"] for r in s["releases"]][-1] == "T-1", s["releases"]
    line: str = releases_line(story_text.render_text(s))
    assert line.count(" | ") == 4 and "+2: rk story --all" in line, line
    assert "0.3.0 2026-01-03 (T-3)" in line and "0.2.0" not in line, line
    full: str = releases_line(story_text.render_text(s, full=True))
    assert "0.1.0 2026-01-01 (T-1)" in full and "+2" not in full, full


def test_html_releases_strip_and_stage_marker() -> None:
    with fixture(release_lines()) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    page: str = story_page.render_html(s)
    strip: str = page.split('id="releases"')[1].split("</section>")[0]
    assert '<span class="rel">0.2.10</span>' in strip, strip
    assert "2026-03-02" in strip and 'title="rk show D-3">D-3<' in strip, strip
    assert 'href="#stage-S-2"' in strip, strip  # the stage it belongs to
    assert strip.index("0.2.10") < strip.index("0.2.9"), "newest first"
    assert "Since 0.2.10: 2 tasks done, 3 decisions" in strip, strip
    assert page.index('id="releases"') < page.index('id="now"'), "near the top"
    summary: str = page.split('id="stage-S-2"')[1].split("</summary>")[0]
    assert "release 0.2.9" in summary, summary  # a marker in the stage


def pinned_lines() -> list[str]:
    return [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:10", "D-1", "decision", "plain one", "done", "S-1"),
        add("2026-01-05T09:11", "D-2", "decision", "cited one", "done", "S-1"),
        add("2026-01-05T09:12", "D-3", "decision", "pinned at add", "done", "S-1",
            pin=True),
        add("2026-01-05T09:13", "D-4", "decision", "pinned later", "done", "S-1"),
        ev("2026-01-05T09:14", "set", "D-4", pin=True),
        add("2026-01-05T09:15", "D-5", "decision", "pin taken back", "done", "S-1",
            pin=True),
        ev("2026-01-05T09:16", "set", "D-5", pin=False),
        add("2026-01-05T09:17", "T-1", "task", "cites", "open", "S-1",
            links=["D-2"]),
        add("2026-01-05T09:18", "T-2", "task", "cites too", "open", "S-1",
            links=["D-2"]),
    ]


def test_pin_marks_and_rank() -> None:
    """The boolean `pin` of the entry (set at add or by a later set, cleared by
    pin=false) ranks first among a stage's decisions and is marked `[pin]`."""
    with fixture(pinned_lines()) as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    h: list[dict[str, Any]] = stage_of(s, "S-1")["decided"]
    assert [x["id"] for x in h] == ["D-4", "D-3", "D-2", "D-5", "D-1"], h
    assert [x["pin"] for x in h] == [True, True, False, False, False], h
    text: str = story_text.render_text(s, full=True)
    decided: str = [ln for ln in text.splitlines() if "decided:" in ln][0]
    assert "D-4 lead: pinned later [pin]" in decided, decided
    assert "D-3 lead: pinned at add [pin]" in text, text
    assert "D-2 lead: cited one [2 cites]" in text, text
    assert "pin taken back [" not in text, "unpinned is not marked"
    page: str = story_page.render_html(s).split('id="now"')[1]  # below the chapters
    row: str = page.split("pinned later")[1].split("</li>")[0]
    assert '<span class="pin">pin</span>' in row, row
    plain: str = page.split("cited one")[1].split("</li>")[0]
    assert 'class="pin"' not in plain, plain


def test_pin_and_milestone_from_the_real_flags() -> None:
    """The fields the kit writes (`rk add --pin`, `rk set --milestone`) are the
    ones the story reads."""
    with tmpdir() as tmp, env(RK_INDEX_DIR=str(tmp / "idx")):
        repo: Path = tmp / "repo"
        (repo / "pm" / "kinds").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("")
        rk_py: Path = stand.SCRIPTS / "rk.py"

        def rk(*argv: str) -> None:
            r: subprocess.CompletedProcess[str] = subprocess.run(
                [sys.executable, "-I", str(rk_py), *argv, "--repo", str(repo)],
                capture_output=True, text=True,
            )
            assert r.returncode == 0, (argv, r.stdout, r.stderr)

        rk("add", "stage", "software-a", "--desc", "d")
        why: tuple[str, ...] = ("--then", "nothing:d", "--because", "d")  # D-636
        rk("add", "decision", "keep it small", "--owner", "user", "--desc", "d",
           "--pin", "--stage", "S-1", *why)
        rk("stage-open", "S-1", "--why", "d", "--why-by", "agent", "--from", "D-1")
        rk("add", "decision", "something else", "--owner", "user", "--desc", "d", *why)
        rk("add", "task", "ship it", "--note", "n", "--desc", "d")
        rk("set", "T-1", "--milestone", "0.9.0")
        rkindex: ModuleType = load("ledger.search.index", "ledger/search/index.py")
        con: Any = rkindex.open_index(repo)
        try:
            s: dict[str, Any] = story_data.build(con)
        finally:
            con.close()
    assert [r["name"] for r in s["releases"]] == ["0.9.0"], s["releases"]
    assert s["releases"][0]["id"] == "T-1" and s["releases"][0]["stage"] == "S-1"
    first: dict[str, Any] = stage_of(s, "S-1")["decided"][0]
    assert (first["id"], first["pin"]) == ("D-1", True), first


def stage_lines(desc: str, decisions: list[tuple[str, str, str]]) -> list[str]:
    """One open stage S-1 with `desc` and decisions (id, owner, title)."""
    lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "", desc=desc)]
    for k, (eid, owner, title) in enumerate(decisions):
        lines.append(add(f"2026-01-05T09:{10 + k:02d}", eid, "decision", title,
                         "done", "S-1", owner=owner))
    return lines


def test_goal_line_sources() -> None:
    """`goal:` is only ever the stage entry's own description (a thin one such as
    `Stage after S-6.` is left out); a spec-approval decision prints as `spec:`
    with its id; a stage with neither prints no such line. The first user decision
    is data (`first_decision`), not a line: it is not the stage's goal."""
    good: str = "Add the local-only mode so a repo works without git history."
    spec: str = "S-1 spec approved: notes and inbox in the viewer"
    decisions: list[tuple[str, str, str]] = [
        ("D-1", "lead", "a lead call first"),
        ("D-2", "user", "an early user call"),
        ("D-3", "user", spec),
        ("D-4", "user", "a later user call"),
    ]
    no_spec: list[tuple[str, str, str]] = [d for d in decisions if d[0] != "D-3"]
    # desc, decisions, goal, spec id, first decision id
    cases: list[tuple[str, list[tuple[str, str, str]], str, str, str]] = [
        (good, decisions, good, "D-3", "D-2"),  # both lines
        ("Stage after S-6.", decisions, "", "D-3", "D-2"),  # filler stays out
        ("Stage after S-6.", no_spec, "", "", "D-2"),  # neither: no line
        ("", no_spec[:1] + no_spec[2:], "", "", "D-4"),
        ("", decisions[:1], "", "", ""),  # only a lead decision
        ("Stage after S-6.", [], "", "", ""),
        (good, [], good, "", ""),
    ]
    for desc, decs, goal, sid, fid in cases:
        s: dict[str, Any] = make(stage_lines(desc, decs))
        b: dict[str, Any] = stage_of(s, "S-1")
        got: tuple[str, str, str] = (
            b["goal"], b["spec"].get("id", ""), b["first_decision"].get("id", ""))
        assert got == (goal, sid, fid), (desc, got)
    s = make(stage_lines("Stage after S-6.", decisions))
    text: str = story_text.render_text(s, full=True)
    page: str = story_page.render_html(s)
    assert f"  spec: {spec} (D-3)" in text, text
    assert "goal:" not in text and "first decision" not in text, text
    assert "Stage after" not in text and "Stage after" not in page
    assert f"spec: {spec} (" in page and "goal:" not in page, "spec only, in page"
    assert "first decision" not in page
    assert stage_of(s, "S-1")["spec"] == {"id": "D-3", "title": spec}
    none: str = story_text.render_text(
        make(stage_lines("Stage after S-6.", no_spec)), full=True)
    assert "goal:" not in none and "spec:" not in none, none
    both: str = story_text.render_text(make(stage_lines(good, decisions)), full=True)
    assert f"  goal: {good}\n  spec: {spec} (D-3)" in both, both


def test_goal_in_every_form_of_a_block() -> None:
    """The goal opens the block of every stage in the text and the folded stage's
    summary on the page."""
    lines: list[str] = []
    for n in range(1, 4):
        lines += [
            add(f"2026-0{n}-01T09:00", f"S-{n}", "stage", f"0{n}-software-s{n}",
                "open", "", desc=f"Stage number {n} exists to do the thing {n}."),
            add(f"2026-0{n}-01T09:10", f"T-{n}", "task", f"task {n}", "done",
                f"S-{n}"),
            ev(f"2026-0{n}-02T09:00", "set", f"S-{n}", status="done"),
        ]
    s: dict[str, Any] = make(lines)
    text: str = story_text.render_text(s, full=True)
    for n in (1, 2, 3):
        assert f"  goal: Stage number {n} exists to do the thing {n}." in text, text
    page: str = story_page.render_html(s)
    summary: str = page.split('id="stage-S-1"')[1].split("</summary>")[0]
    assert "Stage number 1 exists to do the thing 1." in summary, summary
    assert stage_of(s, "S-1")["goal"] == "Stage number 1 exists to do the thing 1."


def test_key_decisions_whole_title_and_owner() -> None:
    """The full block prints up to three decisions with their whole title (a title
    is at most 160 characters), pinned first, then the most cited, each with its
    owner; a chapter cuts a long one at a word end at 110 or more."""
    words: str = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo"
    title: str = " ".join([words] * 3)[:158]  # 158 characters, no cut wanted
    assert len(title) == 158
    lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "", desc="A long enough description here.")]
    for k, (owner, pin) in enumerate([("lead", False), ("user", False),
                                      ("user", True), ("lead", False)]):
        extra: dict[str, Any] = {"pin": True} if pin else {}
        lines.append(add(f"2026-01-05T09:{10 + k:02d}", f"D-{k + 1}", "decision",
                         f"{k + 1} {title}"[:160], "done", "S-1", owner=owner,
                         **extra))
    lines.append(add("2026-01-05T09:30", "T-1", "task", "cites", "open", "S-1",
                     links=["D-2", "D-2"]))
    lines.append(add("2026-01-05T09:31", "T-2", "task", "cites too", "open", "S-1",
                     links=["D-2"]))
    s: dict[str, Any] = make(lines)
    decided: list[dict[str, Any]] = stage_of(s, "S-1")["decided"]
    assert [d["id"] for d in decided] == ["D-3", "D-2", "D-4", "D-1"], decided
    assert all(len(d["title"]) == 160 or len(d["title"]) == 158 or
               d["title"].startswith(str(d["id"][2:]) + " ") for d in decided)
    assert all(not d["title"].endswith("...") for d in decided), decided  # whole
    text: str = story_text.render_text(s, full=True)
    block: list[str] = [ln for ln in text.splitlines() if "decided:" in ln
                        or ln.startswith("           D-")]
    assert len(block) == 3, block  # three, the rest as `+ n more`
    assert block[0].startswith("  decided: D-3 user: 3 alpha bravo"), block
    assert block[0].endswith("[pin]"), block[0]  # whole title, then the tags
    assert block[1].startswith("           D-2 user: 2 alpha"), block
    assert "[2 cites]" in block[1], block[1]
    assert block[2].startswith("           D-4 lead: 4 alpha"), block
    assert "..." not in "".join(block), block
    assert "(+1 more:" in text, text
    # in a chapter it stands as a turning point, cut and wrapped
    said: str = " ".join(story_text.render_text(make([
        add("2026-01-01T09:00", "S-1", "stage", "01-software-s1", "open", ""),
        add("2026-01-01T09:10", "D-1", "decision", f"1 {title}", "done", "S-1",
            owner="user", pin=True),
    ])).split())
    cut: str = said.split("Turns D-1 pinned: ")[1].split("...")[0] + "..."
    kept: str = cut[:-3]
    assert len(kept) >= 110 and f"1 {title}".startswith(kept), (len(kept), cut)
    assert f"1 {title}"[len(kept)] == " ", "cut at a word end"


def test_files_only_where_a_human_learns_something() -> None:
    """A file shows only when it gained and lost lines, both under a few hundred;
    a new file of thousands of lines says nothing."""
    def f(path: str, add_: int, del_: int, commit: str) -> dict[str, object]:
        return {"path": path, "old": "", "status": "M", "add": add_, "del": del_,
                "commit": commit}

    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", "",
            desc="A long enough description here."),
        add("2026-01-05T09:10", "T-1", "task", "work", "done", "S-1",
            files=[f("big_new.py", 4753, 0, "a1"), f("small.py", 15, 3, "a1"),
                   f("huge_edit.py", 900, 700, "a1"), f("only_add.py", 40, 0, "a1")]),
    ]
    s: dict[str, Any] = make(lines)
    assert stage_of(s, "S-1")["files"] == [
        {"path": "small.py", "add": 15, "del": 3}], stage_of(s, "S-1")["files"]
    text: str = story_text.render_text(s, full=True)
    assert "files: small.py +15 -3" in text, text
    for nope in ("big_new.py", "huge_edit.py", "only_add.py"):
        assert nope not in text and nope not in story_page.render_html(s), nope
    none: list[str] = [ln.replace("small.py", "x.py").replace('"add": 15', '"add": 0')
                       for ln in lines]
    s2: dict[str, Any] = make(none)
    assert "files:" not in story_text.render_text(s2, full=True), s2
    assert "<dt>files</dt>" not in story_page.render_html(s2)


def test_trace_path_one_commit_printed_once() -> None:
    """Several integrating tasks that carry one commit's +/- are one line."""
    one: dict[str, object] = {"path": "src/x.py", "old": "", "status": "M",
                              "add": 15, "del": 3, "commit": "c0ffee1"}
    other: dict[str, object] = {"path": "src/x.py", "old": "", "status": "M",
                                "add": 7, "del": 1, "commit": "bad1dea"}
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "the ruling", "done", "S-1",
            owner="user"),
        add("2026-01-05T09:02", "T-1", "task", "first", "done", "S-1",
            files=[one], links=["D-1"]),
        add("2026-01-05T09:03", "T-2", "task", "integration 1", "done", "S-1",
            files=[one], links=["D-1"]),
        add("2026-01-05T09:04", "T-3", "task", "integration 2", "done", "S-1",
            files=[one]),
        add("2026-01-05T09:05", "T-4", "task", "own change", "done", "S-1",
            files=[other]),
    ]
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "src/x.py")
        text: str = trace_mod.render_trace(tr)
    assert [n["id"] for n in tr["nodes"] if n["depth"] == 1] == [
        "T-4", "T-3", "T-2", "T-1"], tr["nodes"]  # the data keeps every entry
    changed: list[str] = [ln for ln in text.splitlines() if "CHANGED BY" in ln]
    assert len(changed) == 2, text
    assert changed[0].startswith("  CHANGED BY  T-4 ") and "+7 -1" in changed[0]
    assert changed[1].count("+15 -3") == 1, changed[1]
    assert "same commit c0ffee1: T-2, T-1" in changed[1], changed[1]
    assert text.count("RULED BY?: D-1 ") == 1, text  # the ruling once, not per task


def test_no_stage_wording_and_saved_page_note() -> None:
    s: dict[str, Any] = make()
    text: str = story_text.render_text(s)
    assert "outside a stage: 1 entry" in text and "unstaged" not in text, text
    page: str = story_page.render_html(s)
    assert "Outside a stage: 1 entry" in page and "unstaged" not in page.lower()
    note: str = "<code>rk ui</code> opens on the status page, where they are links"
    assert page.index("<h1>") < page.index(note) < page.index('id="releases"')
    assert "/story" not in page + text, "the served page is gone (D-661)"


def test_html_has_no_link_to_a_server() -> None:
    """The page is a saved file: its links stay inside it (D-661)."""
    with fixture() as (_repo, con):
        page: str = story_page.render_html(story_data.build(con))
    links: list[str] = re.findall(r'href="([^"]*)"', page)
    assert links and all(x.startswith("#stage-") for x in links), links


def test_html_strip_labels_are_not_cut() -> None:
    """DB-137: a stage bar shorter than its label keeps the whole label: every
    bar has a minimum width that fits it and never starts so late that it runs
    past the strip's right end."""
    with fixture() as (_repo, con):
        s: dict[str, Any] = story_data.build(con)
    page: str = story_page.render_html(s)
    strip: str = page.split('class="strip"')[1].split('<div class="axis">')[0]
    bars: list[str] = re.findall(r'<a class="(?:open|done)"[^>]*>', strip)
    assert bars and all('style="left:min(' in b for b in bars), bars
    assert "min-width:3.4em" in story_page.CSS.split(".row a{")[1].split("}")[0]


def test_main_accepts_the_command_name() -> None:
    """rk.py hands over argv with the command first: `story --format json`."""
    with fixture() as (repo, _con):
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["story", "--repo", str(repo), "--format", "json"]) == 0
            assert story.main(["story", "--repo", str(repo), "--all"]) == 0
    assert json.loads(out.getvalue().splitlines()[0])["releases"] == []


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
            owner="user", links=["DF-1"], desc="First sentence. Second one. Third."),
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
    assert "D-3" not in ids(tr), "D-3 only replaces D-2: a chain, not a branch"
    assert tr["open_ends"] == ["T-2", "DB-1"], tr["open_ends"]
    assert {(e["a"], e["b"]) for e in tr["edges"]} == {
        ("D-2", "T-1"), ("D-1", "D-2"), ("T-1", "T-2"), ("T-1", "DB-1"),
        ("T-2", "D-4")}, tr["edges"]
    h: dict[str, Any] = tr["head"]
    assert (h["id"], h["status"], h["stage"]["id"]) == ("T-1", "done", "S-1"), h
    assert tr["cut"] == [], tr["cut"]


def test_trace_depth_and_side() -> None:
    with fixture(trace_lines()) as (_repo, con):
        one: dict[str, Any] = trace_mod.trace(con, "T-1", depth=1)
        up: dict[str, Any] = trace_mod.trace(con, "T-1", side="up")
        down: dict[str, Any] = trace_mod.trace(con, "T-1", side="down")
    assert sorted(ids(one)) == ["D-2", "DB-1", "T-2"], one["nodes"]
    assert ids(up) == ["D-2", "D-1"], up["nodes"]
    assert sorted(ids(down)) == ["D-4", "DB-1", "T-2"], down["nodes"]


def test_trace_superseded_root_points_to_the_end() -> None:
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "D-2")
        end: dict[str, Any] = trace_mod.trace(con, "D-3")
    h: dict[str, Any] = tr["head"]
    assert h["chain"] == ["D-2", "D-3"], h
    assert (h["superseded_by"], h["in_force"]) == ("D-3", "D-3"), h
    first: list[str] = trace_mod.render_trace(tr).splitlines()[:3]
    at: str = datetime.datetime.fromisoformat(
        "2026-01-05T09:03:00+01:00").astimezone().strftime("%Y-%m-%d %H:%M")
    assert first[0] == f"D-2 decision superseded (user) in S-1 (open), created {at}", (
        first)
    assert first[1] == "  SUPERSEDED by D-3; in force now: D-3", first
    assert first[2] == "  chain: D-2 -> D-3", first
    assert ids(tr, "up") == ["D-1", "DF-1"], tr["nodes"]
    assert "T-1" in ids(tr, "down"), tr["nodes"]
    # the entry that replaced another: the chain names both, no branch for it
    assert end["head"]["chain"] == ["D-2", "D-3"] and "D-2" not in ids(end), end


def test_trace_head_says_when_to_the_minute() -> None:  # T-561
    at: str = "2026-01-05T09:00"
    lines: list[str] = [
        add(at, "S-1", "stage", "01-software-x", "open", ""),
        add(at, "EV-1", "event", "the store arrived", "done", "S-1"),
        add(at, "EV-2", "event", "only the day is known", "done", "S-1",
            date="2026-01-06"),
    ]
    local: str = datetime.datetime.fromisoformat(  # `ev` writes it in +01:00
        at + ":00+01:00").astimezone().strftime("%Y-%m-%d %H:%M")
    with fixture(lines) as (_repo, con):
        one: dict[str, Any] = trace_mod.trace(con, "EV-1")
        two: dict[str, Any] = trace_mod.trace(con, "EV-2")
    got: tuple[str, str] = (one["head"]["created"], two["head"]["created"])
    assert got == (local, "2026-01-06"), (got, local)
    first: str = trace_mod.render_trace(one).splitlines()[0]
    assert f", created {local}" in first, first


def test_trace_text_shape() -> None:
    with fixture(trace_lines()) as (_repo, con):
        text: str = trace_mod.render_trace(trace_mod.trace(con, "T-1"))
    at: str = datetime.datetime.fromisoformat(
        "2026-01-05T09:04:00+01:00").astimezone().strftime("%Y-%m-%d %H:%M")
    assert text.splitlines() == [
        f"T-1 task done (lead) in S-1 (open), created {at}"
        " | built by lead, no check recorded",
        "  write the store",
        "UP: why it exists",
        "  RULED BY?",
        "    D-2 decision superseded (user) keep one writer",
        "      RULED BY: D-1 decision done (user) use plain files",
        "DOWN: what came of it",
        "  THEN",
        "    T-2 task running (lead) fix the store [1 commit, 1 file] | owner: lead",
        "      DECIDED AFTER: D-4 decision done (user) later ruling [pin]",
        "  RAISED",
        "    DB-1 debt open (lead) no locking",
        trace_mod.GUESS_NOTE,
        "open ends: T-2, DB-1",
    ], text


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


def test_trace_labels_a_review_checked_by() -> None:  # T-561
    with fixture(check_lines()) as (_repo, con):
        below_d: dict[str, Any] = trace_mod.trace(con, "D-1", depth=1)
        below_t: dict[str, Any] = trace_mod.trace(con, "T-1", side="down")
    got: dict[str, str] = {n["id"]: n["label"] for n in below_d["nodes"]}
    assert got["T-11"] == "CHECKED BY?", got  # below a decision, "Review:"
    assert got["T-1"] == "BUILT BY?", got  # D-1 does not say what carries it out
    mine: dict[str, str] = {n["id"]: n["label"] for n in below_t["nodes"]}
    assert mine["T-10"] == "CHECKED BY?", mine  # by its owner
    assert mine["T-12"] == "THEN", mine  # "review" in the middle of a title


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


def test_trace_says_a_review_reviewed() -> None:  # T-561
    """A review that is the root or left of it: not built, and nothing about checks."""
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "review: code fixes", "done", "S-1",
            "crit1"),
        add("2026-01-05T09:02", "DB-1", "debt", "found later", "open", "S-1",
            links=["T-1"]),
        add("2026-01-05T09:03", "T-2", "task", "look again", "done", "S-1",
            "crit2", links=["T-1"]),
    ]
    with fixture(lines) as (_repo, con):
        root: dict[str, Any] = trace_mod.trace(con, "T-1")
        left: dict[str, Any] = trace_mod.trace(con, "DB-1")
    assert root["head"]["review"] is True and node_of(left, "T-1")["review"] is True
    assert node_of(left, "T-1")["label"] == "FOLLOWS", left["nodes"]
    for tr in (root, left):
        text: str = trace_mod.render_trace(tr)
        (own,) = [x for x in text.splitlines() if "T-1 task" in x]
        assert own.endswith(" | reviewed by crit1?"), text
        assert "built by" not in own and "check" not in own.split("|")[1], own


def test_trace_explains_the_mark_of_a_review_alone() -> None:  # T-820
    """No link, so no label: only the first line has a "?", and it is explained."""
    with fixture([
        add("2026-01-05T09:01", "T-1", "task", "review: all", "done", "", "crit1"),
        add("2026-01-05T09:02", "T-2", "task", "the work", "done", "", "exp1"),
    ]) as (_repo, con):
        for root, marked in (("T-1", True), ("T-2", False)):
            text: str = trace_mod.render_trace(trace_mod.trace(con, root))
            assert (trace_mod.GUESS_NOTE in text) is marked, text


def test_trace_names_the_three_newest_checks() -> None:  # T-561
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "build", "done", "S-1"),
    ]
    for k in range(2, 7):
        lines.append(add(f"2026-01-05T09:1{k}", f"T-{k}", "task", "REVIEW it",
                         "done", "S-1", links=["T-1"]))
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-1")
    h: dict[str, Any] = tr["head"]
    assert [c["id"] for c in h["checks"]] == ["T-6", "T-5", "T-4"], h
    assert h["checks_more"] == 2, h
    first: str = trace_mod.render_trace(tr).splitlines()[0]
    assert first.endswith(
        "| built by lead, checked in T-6?, T-5?, T-4?, + 2 more"), first


def test_trace_counts_a_review_that_names_the_task() -> None:  # T-561
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "review of what comes: T-20", "done",
            "S-1", "crit1"),  # written before T-20: no check of it
    ]
    for k in range(19, 31):
        lines.append(add(f"2026-01-05T10:{k}", f"T-{k}", "task", f"part {k}",
                         "done", "S-1", "exp1"))
    lines += [
        add("2026-01-06T09:00", "T-40", "task",
            "review round 1: T-20..T-22, T-24 to T-25, T-27-T-28 and t/T-30",
            "done", "S-1", "critic"),
        add("2026-01-06T09:01", "T-41", "task", "review: T-23", "dropped", "S-1"),
        add("2026-01-06T09:02", "T-42", "task", "use what T-26 made", "done", "S-1"),
    ]
    with fixture(lines) as (_repo, con):
        got: dict[str, list[dict[str, Any]]] = {
            f"T-{k}": trace_mod.trace(con, f"T-{k}")["head"]["checks"]
            for k in range(19, 31)
        }
    assert [k for k, v in got.items() if v] == [
        f"T-{k}" for k in (20, 21, 22, 24, 25, 27, 28, 30)], got
    assert got["T-20"] == [
        {"id": "T-40", "owner": "critic", "status": "done", "by": "critic"}], got


def test_trace_says_built_and_checked_only_of_what_is_finished() -> None:  # A8
    states: tuple[str, ...] = (
        "open", "running", "staged", "done", "shelved", "dropped")
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "use a store", "done", "S-1",
            then=", ".join(f"T-{10 + k}" for k in range(len(states)))),
        add("2026-01-05T09:02", "T-1", "task", "the store", "done", "S-1", "exp1"),
    ]
    for k, status in enumerate(states):
        lines.append(add(f"2026-01-05T10:0{k}", f"T-{10 + k}", "task",
                         f"build {status}", status, "S-1", "exp1", links=["D-1"]))
        lines.append(add(f"2026-01-05T11:0{k}", f"T-{20 + k}", "task",
                         f"review: {status}", status, "S-1", "crit1",
                         links=["T-1"]))
    with fixture(lines) as (_repo, con):
        built: dict[str, Any] = trace_mod.trace(con, "D-1")
        checked: dict[str, Any] = trace_mod.trace(con, "T-1")
        roots: dict[str, str] = {
            status: trace_mod.render_trace(
                trace_mod.trace(con, f"T-{20 + k}")).splitlines()[0]
            for k, status in enumerate(states)}
    for tr, done, other, base in (
        (built, "BUILT BY", "WORK", 10), (checked, "CHECKED BY?", "REVIEW?", 20),
    ):
        under: str = ""
        got: dict[str, str] = {}
        for line in trace_mod.render_trace(tr).splitlines():
            if line.startswith("  ") and line.strip() in (done, other):
                under = line.strip()
            elif line.startswith(f"    T-{base // 10}"):
                got[line.split()[2]] = under
        assert got == {s: done if s in ("done", "staged") else other
                       for s in states}, (done, got)
        # the JSON label is the relation's: the page takes line and colour from it
        assert {n["label"] for n in tr["nodes"] if n["id"] != "T-1"
                and n["id"].startswith(f"T-{base // 10}")} == {done}, tr["nodes"]
    for status, first in roots.items():
        want: str = "reviewed by crit1?" if status in ("done", "staged") else (
            "owner: crit1")
        assert first.endswith(f" | {want}"), (status, first)


def test_trace_names_everyone_who_held_a_task() -> None:  # T-561
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "build", "open", "S-1"),
        ev("2026-01-05T09:02", "set", "T-1", owner="sr1"),  # before the start
        ev("2026-01-05T09:03", "set", "T-1", status="running", owner="exp1"),
        ev("2026-01-05T09:04", "set", "T-1", owner="exp2"),
        ev("2026-01-05T09:05", "set", "T-1", owner="exp1"),  # again: once
        ev("2026-01-05T09:06", "set", "T-1", owner="lead", status="done"),
        add("2026-01-05T09:07", "T-2", "task", "logged as done", "done", "S-1", "jr1"),
    ]
    with fixture(lines) as (repo, con):
        one: dict[str, Any] = trace_mod.trace(con, "T-1", repo=repo)
        two: dict[str, Any] = trace_mod.trace(con, "T-2", repo=repo)
    assert one["head"]["built"] == "exp1, exp2, lead", one["head"]
    assert two["head"]["built"] == "jr1", two["head"]
    assert trace_mod.render_trace(one).splitlines()[0].endswith(
        " | built by exp1, exp2, lead, no check recorded")


def test_trace_names_a_checker_only_if_a_critic() -> None:  # T-561
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "T-1", "task", "build", "dropped", "S-1", "exp1"),
        add("2026-01-05T09:02", "T-2", "task", "review: build", "done", "S-1",
            links=["T-1"]),
    ]
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-2")
        of: dict[str, Any] = trace_mod.trace(con, "T-1")
    assert tr["head"]["by"] == "" and of["head"]["checks"][0]["by"] == ""
    assert trace_mod.render_trace(tr).splitlines()[0].endswith(" | a review?")
    assert trace_mod.render_trace(of).splitlines()[0].endswith(" | owner: exp1")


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


def test_trace_shows_what_came_of_it_below_a_long_way_up() -> None:
    lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "")]
    above: list[str] = [f"D-{k}" for k in range(1, 36)]
    for k, eid in enumerate(above, 1):
        lines.append(add(f"2026-01-05T10:{k:02d}", eid, "decision", f"rule {k}",
                         "done", "S-1"))
    lines.append(add("2026-01-06T09:00", "T-1", "task", "the root", "done", "S-1",
                     links=above))
    for k in range(2, 5):
        lines.append(add(f"2026-01-07T09:0{k}", f"T-{k}", "task", f"after {k}",
                         "open", "S-1", links=["T-1"]))
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-1")
    assert ids(tr, "down") == ["T-2", "T-3", "T-4"], (ids(tr, "down"), tr["cut"])
    text: str = trace_mod.render_trace(tr)
    assert len(text.splitlines()) <= 40, text
    assert all(f"T-{k} task" in text for k in range(2, 5)), text
    assert "rk trace T-1 --json" in text, text  # what was cut can be had


def test_trace_line_cap() -> None:
    """The text ends in the command that shows the rest, the foot stays."""
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-1")
    old: int = trace_mod.TRACE_LINES
    trace_mod.TRACE_LINES = 8
    try:
        lines: list[str] = trace_mod.render_trace(tr).splitlines()
    finally:
        trace_mod.TRACE_LINES = old
    assert len(lines) == 8, lines
    assert lines[-3] == "... 7 more lines: rk trace T-1 --json", lines
    assert lines[-2] == trace_mod.GUESS_NOTE, lines
    assert lines[-1] == "open ends: T-2, DB-1", lines


def test_trace_per_parent_cap() -> None:
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "root", "done", "S-1"),
        add("2026-01-05T09:02", "T-1", "task", "child", "done", "S-1", links=["D-1"]),
    ]
    for k in range(2, 8):
        lines.append(add(f"2026-01-05T09:1{k}", f"DB-{k}", "debt", f"debt {k}",
                         "done", "S-1", links=["T-1"]))
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "D-1", side="down")
    assert ids(tr) == ["T-1", "DB-2", "DB-3", "DB-4"], tr["nodes"]  # 3 per parent
    assert node_of(tr, "T-1")["more"] == 3, node_of(tr, "T-1")
    assert "      + 3 more" in trace_mod.render_trace(tr), trace_mod.render_trace(tr)


def test_trace_more_counts_only_what_no_card_draws() -> None:
    """T-1 leaves out DB-5 and DB-6 (3 per parent); T-2 draws DB-5 further down, so
    only DB-6 is missing: in the data for the viewer and in the text (T-713)."""
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "01-software-x", "open", ""),
        add("2026-01-05T09:01", "D-1", "decision", "root", "done", "S-1"),
        add("2026-01-05T09:02", "T-1", "task", "child", "done", "S-1", links=["D-1"]),
        add("2026-01-05T09:03", "T-2", "task", "other", "done", "S-1", links=["D-1"]),
    ]
    for k in range(2, 7):
        lines.append(add(f"2026-01-05T09:1{k}", f"DB-{k}", "debt", f"debt {k}", "done",
                         "S-1", links=["T-1", "T-2"] if k == 5 else ["T-1"]))
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "D-1", side="down")
    assert ids(tr) == ["T-1", "T-2", "DB-2", "DB-3", "DB-4", "DB-5"], tr["nodes"]
    assert node_of(tr, "DB-5")["parent"] == "T-2", node_of(tr, "DB-5")
    assert {n["id"]: n["more"] for n in tr["nodes"] if n["more"]} == {"T-1": 1}, tr
    text: str = trace_mod.render_trace(tr)
    said: list[str] = [ln.strip() for ln in text.splitlines() if " more" in ln]
    assert said == ["+ 1 more"], text


def test_trace_path() -> None:
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "src/store.py")
        text: str = trace_mod.render_trace(tr)
        same: dict[str, Any] = trace_mod.trace(con, "./src/store.py")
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


def test_trace_path_names_the_events_behind_a_task() -> None:  # D-641
    """A decision that became an event is still the reason of the task, under the
    label that the trace of the task gives it."""
    lines: list[str] = [
        *trace_lines(),
        ev("2026-01-08T09:00", "set", "D-2", type="event"),
        add("2026-01-08T09:01", "D-5", "decision", "a ruling", "done", "S-1"),
        add("2026-01-08T09:02", "E-1", "event", "said so", "done", "S-1"),
        add("2026-01-08T09:03", "T-3", "task", "third", "done", "S-1",
            links=["E-1", "D-5", "T-1"], files=[{
                "path": "src/new.py", "old": "", "status": "A", "add": 1, "del": 0,
                "commit": "fff1234"}]),
        add("2026-01-08T09:04", "E-2", "event", "after it", "done", "S-1",
            links=["T-3"]),
    ]
    with fixture(lines) as (_repo, con):
        old: dict[str, Any] = trace_mod.trace(con, "src/store.py")
        new: dict[str, Any] = trace_mod.trace(con, "src/new.py")
        task: dict[str, Any] = trace_mod.trace(con, "T-1", side="up", depth=1)
    d2: dict[str, Any] = node_of(old, "D-2")
    assert (d2["parent"], d2["label"], d2["type"]) == ("T-1", "EARLIER", "event"), d2
    assert d2["label"] == node_of(task, "D-2")["label"], task["nodes"]
    assert "      EARLIER: D-2 event " in trace_mod.render_trace(old), old["nodes"]
    # beside a decision, which keeps its label; no task, and nothing logged later
    assert [(n["id"], n["label"]) for n in new["nodes"]] == [
        ("T-3", "CHANGED BY"), ("D-5", "RULED BY?"), ("E-1", "EARLIER")], new["nodes"]


def test_trace_main_cli() -> None:
    with fixture(trace_lines()) as (repo, _con):
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["trace", "T-1", "--repo", str(repo)]) == 0
        assert out.getvalue().startswith("T-1 task done"), out.getvalue()[:80]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["trace", "T-1", "--up", "--depth", "1", "--json",
                               "--repo", str(repo)]) == 0
        raw: str = out.getvalue()
        assert raw.count("\n") == 1, raw[:80]
        got: dict[str, Any] = json.loads(raw)
        assert set(got) >= {"root", "nodes", "edges", "cut"}, set(got)
        assert [n["id"] for n in got["nodes"]] == ["D-2"], got["nodes"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["trace", "src/store.py", "--repo", str(repo)]) == 0
        assert out.getvalue().startswith("src/store.py  named by"), out.getvalue()
        err: io.StringIO = io.StringIO()
        with contextlib.redirect_stderr(err):
            assert story.main(["trace", "T-99", "--repo", str(repo)]) == 1
            assert "T-99" in err.getvalue(), err.getvalue()
            try:
                story.main(["trace", "T-1", "--up", "--down", "--repo", str(repo)])
                raise AssertionError("--up and --down together are refused")
            except SystemExit as e:
                assert e.code == 2, e.code
    assert story.COMMANDS == ("story", "trace"), story.COMMANDS


def test_trace_debt_and_its_tasks() -> None:  # DB-358, D-734
    """A task that names a debt is below it and the debt above the task, whatever their
    age; a task that only links it is LINKED, as the debt is from there; a review may be
    a check."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "T-1", "task", "found and fixed it", "done", "S-1",
            links=["DB-1"], fixes="DB-1"),
        add(at(2), "DB-1", "debt", "the fault", "open", "S-1", links=["T-1"]),
        add(at(3), "T-2", "task", "the rest", "running", "S-1", fixes="DB-1"),
        add(at(4), "T-3", "task", "beside it", "done", "S-1", links=["DB-1"]),
        add(at(5), "T-4", "task", "Review: the fix", "done", "S-1", links=["DB-1"]),
        add(at(6), "DB-2", "debt", "found by T-3", "open", "S-1", links=["T-3"]),
    ]
    with fixture(lines) as (_repo, con):
        debt: dict[str, Any] = trace_mod.trace(con, "DB-1", depth=1)
        task: dict[str, Any] = trace_mod.trace(con, "T-1", depth=1)
        only: dict[str, Any] = trace_mod.trace(con, "T-3", depth=1)
    assert {(n["id"], n["side"], n["label"]) for n in debt["nodes"]} == {
        ("T-1", "down", "BUILT BY"), ("T-2", "down", "BUILT BY"),
        ("T-3", "down", "LINKED"), ("T-4", "down", "CHECKED BY?"),
    }, debt["nodes"]
    heads: list[str] = [
        x.strip() for x in trace_mod.render_trace(debt).splitlines()
        if x.startswith("  ") and not x.startswith("   ") and x.isupper()
    ]
    assert heads == ["BUILT BY", "WORK", "CHECKED BY?", "LINKED"], heads
    assert {(n["id"], n["side"], n["label"]) for n in task["nodes"]} == {
        ("DB-1", "up", "REPAIRS")}, task["nodes"]
    assert {(n["id"], n["side"], n["label"]) for n in only["nodes"]} == {
        ("DB-1", "up", "LINKED"), ("DB-2", "down", "RAISED")}, only["nodes"]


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
    age: tuple[str, ...] = ("D-1", "T-1", "DB-1", "T-2")
    with fixture(found_and_fixed()) as (_repo, con):
        for root, nodes in want.items():
            assert lineage(tr := trace_mod.trace(con, root)) == nodes, (root, lineage(tr))
            assert all(
                age.index(e["a"]) < age.index(e["b"]) for e in tr["edges"]), tr["edges"]
        up: dict[str, Any] = trace_mod.trace(con, "T-1", side="up")
        down: dict[str, Any] = trace_mod.trace(con, "T-1", side="down")
        text: str = trace_mod.render_trace(trace_mod.trace(con, "DB-1"))
    assert lineage(up) == want["T-1"] and down["nodes"] == [], (up, down)
    assert "    T-1 task done" in text and "      RULED BY?: D-1 " in text, text


def test_trace_with_fixes_loses_no_entry() -> None:
    """What a trace shows when no task says `fixes`, it shows when they do."""
    at: Callable[[int], str] = "2026-01-05T10:{:02}".format
    more: tuple[str, ...] = (
        add(at(0), "T-3", "task", "Review: the fix", "done", "S-1",
            links=["DB-1", "T-1"]),
        add(at(1), "D-2", "decision", "later", "done", "S-1", links=["DB-1", "T-2"]),
        add(at(2), "DB-2", "debt", "another", "open", "S-1", links=["T-2", "T-3"]),
        add(at(3), "T-4", "task", "last", "open", "S-1", links=["DB-2", "D-2"]),
    )
    seen: list[dict[tuple[str, int], list[str]]] = []
    for fixes in (False, True):
        with fixture(found_and_fixed(*more, fixes=fixes)) as (_repo, con):
            seen.append({
                (root, depth): ids(trace_mod.trace(con, root, depth))
                for root in ("D-1", "T-1", "DB-1", "T-2", "T-3", "D-2", "DB-2", "T-4")
                for depth in (1, 2, 3)
            })
    old, new = seen
    for k, now in new.items():
        assert set(old[k]) <= set(now) and len(now) == len(set(now)), (k, old[k], now)


def test_trace_shows_who_else_repairs_the_debt() -> None:
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "DB-1", "debt", "the fault", "open", "S-1"),
        *(add(at(n + 1), f"T-{n}", "task", f"part {n}", "done", "S-1",
              links=["DB-1"], fixes="DB-1") for n in range(1, 7)),
        add(at(9), "T-9", "task", "beside it", "done", "S-1", links=["DB-1"]),
    ]
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-2")
        near: dict[str, Any] = trace_mod.trace(con, "T-2", depth=1)
    assert lineage(tr) == [("T-2", "up", "REPAIRS", "DB-1"), *(
        ("DB-1", "up", "BUILT BY", t) for t in ("T-1", "T-3", "T-4"))], lineage(tr)
    assert node_of(tr, "DB-1")["more"] == 2, "T-5 and T-6"
    assert ids(near) == ["DB-1"], near["nodes"]


def test_trace_counts_what_is_behind_another_repairer() -> None:
    """T-2, which repairs the debt of T-1 too, is not walked further: what the next step
    would show is counted, and only when the depth allows that step."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "D-1", "decision", "why T-2 exists", "done", "S-1"),
        add(at(2), "DB-1", "debt", "the fault", "open", "S-1"),
        add(at(3), "T-1", "task", "one half", "done", "S-1", fixes="DB-1"),
        add(at(4), "T-2", "task", "other half", "done", "S-1", links=["D-1"],
            fixes="DB-1"),
    ]
    with fixture(lines) as (_repo, con):
        for depth, more in ((2, 0), (3, 1)):
            tr: dict[str, Any] = trace_mod.trace(con, "T-1", depth, "up")
            assert ids(tr) == ["DB-1", "T-2"], tr["nodes"]
            assert node_of(tr, "T-2")["more"] == more, (depth, tr["nodes"])


def test_trace_adds_no_other_repairer_at_a_hub() -> None:
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "DB-1", "debt", "the fault", "open", "S-1"),
        *(add(at(n + 1), f"T-{n}", "task", f"part {n}", "done", "S-1", fixes="DB-1")
          for n in range(1, trace_mod.HUB + 2)),
    ]
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "T-2")
    assert ids(tr) == ["DB-1"], tr["nodes"]
    assert [c["id"] for c in tr["cut"]] == ["DB-1"], "said, not left out silently"


def then_lines(**then: str) -> list[str]:
    """T-1, then D-1 with `then`, then the tasks T-2 and T-3; each task is linked with
    the decision."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    return [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "T-1", "task", "planned before", "done", "S-1", commits=["abc1234"]),
        add(at(2), "D-1", "decision", "do it", "done", "S-1", links=["T-1"], **then),
        add(at(3), "T-2", "task", "a second part", "done", "S-1", links=["D-1"]),
        add(at(4), "T-3", "task", "beside it", "open", "S-1", links=["D-1"]),
    ]


def test_trace_builder_of_a_decision() -> None:  # DB-364
    """The tasks that a decision names built it, whatever their age, and the others are
    linked; without a record a later task is a guess that says so."""
    for then, want in (
        ({"then": "T-1, T-2"}, [
            ("T-1", "down", "BUILT BY"), ("T-2", "down", "BUILT BY"),
            ("T-3", "down", "LINKED")]),
        ({"then": "later: in the next stage"}, [
            ("T-1", "up", "FOLLOWS"), ("T-2", "down", "LINKED"),
            ("T-3", "down", "LINKED")]),
        ({}, [
            ("T-1", "up", "FOLLOWS"), ("T-2", "down", "BUILT BY?"),
            ("T-3", "down", "BUILT BY?")]),
    ):
        with fixture(then_lines(**then)) as (_repo, con):
            tr: dict[str, Any] = trace_mod.trace(con, "D-1", depth=1)
            task: dict[str, Any] = trace_mod.trace(con, "T-1", depth=1)
        got: list[tuple[str, str, str]] = [
            (n["id"], n["side"], n["label"]) for n in tr["nodes"]]
        assert got == want, (then, got)
        text: str = trace_mod.render_trace(tr)
        assert text.count(trace_mod.GUESS_NOTE) == (not then), text
        assert ("  WORK?\n" in text) == (not then), text  # T-3 is not finished
        named: bool = "T-1" in then.get("then", "")
        assert lineage(task) == [
            ("T-1", "up", "RULED BY", "D-1") if named
            else ("T-1", "down", "DECIDED AFTER", "D-1")], (then, task["nodes"])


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


def test_trace_builder_of_a_decision_that_names_a_debt() -> None:
    """The task that repairs the debt carries the decision out; one beside it is linked."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "DB-1", "debt", "the fault", "open", "S-1"),
        add(at(2), "D-1", "decision", "repair it", "done", "S-1", links=["DB-1"],
            then="DB-1"),
        add(at(3), "T-1", "task", "the repair", "done", "S-1", links=["D-1"],
            fixes="DB-1"),
        add(at(4), "T-2", "task", "beside it", "done", "S-1", links=["D-1"]),
    ]
    with fixture(lines) as (_repo, con):
        tr: dict[str, Any] = trace_mod.trace(con, "D-1", depth=1)
        task: dict[str, Any] = trace_mod.trace(con, "T-1", depth=1)
    assert lineage(tr) == [
        ("D-1", "up", "BECAUSE OF", "DB-1"), ("D-1", "down", "BUILT BY", "T-1"),
        ("D-1", "down", "LINKED", "T-2")], tr["nodes"]
    assert node_of(task, "D-1")["label"] == "RULED BY", task["nodes"]


def test_trace_counts_the_reasons_of_a_younger_decision() -> None:
    """D-1 stands above T-1, which it names, but is younger: what it goes back to is
    counted, unless it is drawn elsewhere or lies beyond the depth."""
    at: Callable[[int], str] = "2026-01-05T09:{:02}".format
    lines: list[str] = [
        add(at(0), "S-1", "stage", "01-software-x", "open", ""),
        add(at(1), "D-8", "decision", "the ground of both", "done", "S-1"),
        add(at(2), "D-9", "decision", "the ground of D-1", "done", "S-1"),
        add(at(3), "T-1", "task", "planned before", "done", "S-1", links=["D-8"]),
        add(at(4), "D-1", "decision", "do it", "done", "S-1",
            links=["T-1", "D-8", "D-9"], then="T-1"),
    ]
    with fixture(lines) as (_repo, con):
        for depth, more in ((1, 0), (2, 1)):
            tr: dict[str, Any] = trace_mod.trace(con, "T-1", depth, "up")
            assert ids(tr) == ["D-8", "D-1"], tr["nodes"]
            assert node_of(tr, "D-1")["more"] == more, (depth, tr["nodes"])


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
    con: Any = load("ledger.search.index", "ledger/search/index.py").open_index(repo)
    try:
        yield con
    finally:
        con.close()


def built(repo: Path, **kw: str) -> dict[str, Any]:
    with index_of(repo) as con:
        return story_data.build(con, repo=repo, **kw)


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
        st: dict[str, Any] = story_data.build(con, visit=VISIT)["strip"]
    assert (st["since"], st["known"]) == (VISIT, True), st
    got: list[tuple[str, str, str, bool]] = [
        (x["id"], x["kind"], x["what"], x["shown"]) for x in st["items"]
    ]
    assert got == [
        ("T-2", "other", "started", False),
        ("D-2", "decision", "decided", True),
        ("D-1", "decision", "replaced by D-2", True),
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


@mock.patch.object(story_overview, "ITEMS_MAX", 200)
def test_strip_keeps_the_newest() -> None:
    lines: list[str] = [
        add(f"2026-01-06T{13 + k // 60}:{k % 60:02d}", f"T-{k + 1}", "task", f"t{k}",
            "open", "") for k in range(230)
    ]
    with fixture(lines) as (_repo, con):
        st: dict[str, Any] = story_data.build(con, visit=VISIT)["strip"]
        # another offset, the same moment: T-1 is as old as the visit, T-2 younger
        late: dict[str, Any] = story_data.build(
            con, visit="2026-01-06T12:00:30+00:00")["strip"]
    assert (len(st["items"]), st["items_total"]) == (200, 230), st["items_total"]
    assert [st["items"][k]["id"] for k in (0, -1)] == ["T-31", "T-230"], st["items"]
    assert late["items_total"] == 229, late["items_total"]
    assert st["counts"] == {"other": 230}, st["counts"]  # before the cut


@mock.patch.object(story_overview, "ITEMS_MAX", 200)
def test_strip_cut_takes_what_matters_first() -> None:
    """300 starts and additions push out no release: the 200 places go by kind, then
    to the newest; the items still stand oldest first."""
    def crowd(first: int, status: str, hour: int, n: int) -> list[str]:
        return [
            add(f"2026-01-06T{hour + k // 60}:{k % 60:02d}", f"T-{first + k}", "task",
                f"t{k}", status, "") for k in range(n)
        ]

    old: list[str] = [
        add("2026-01-06T13:00", "D-1", "decision", "ship it", "done", ""),
        ev("2026-01-06T13:01", "set", "D-1", milestone="1.0"),
    ]
    for more, other, done in ((crowd(1, "open", 14, 300), 198, 0),
                              (crowd(1, "done", 14, 250), 0, 198)):
        with fixture([*old, *more]) as (_repo, con):
            s: dict[str, Any] = story_data.build(con, visit=VISIT)
        st: dict[str, Any] = s["strip"]
        kinds: list[str] = [x["kind"] for x in st["items"]]
        assert (kinds.count("release"), kinds.count("decision")) == (1, 1), kinds
        assert (kinds.count("other"), kinds.count("done")) == (other, done), kinds
        assert st["items_total"] == len(more) + 2 == sum(st["counts"].values()), st
        times: list[str] = [x["ts"] for x in st["items"]]
        assert times == sorted(times) and len(times) == 200, times
        assert st["items"][-1]["id"] == f"T-{len(more)}", "the newest of its kind"
        said: list[str] = strip_text(story_text.render_text(s))
        assert any("D-1 released 1.0: ship it" in x for x in said), said
        assert "the newest" not in "\n".join(said), said
    # events nobody marked are hidden by default: they take no place from finished work
    noted: list[str] = [
        add(f"2026-01-06T{20 + k // 60}:{k % 60:02d}", f"E-{k + 1}", "event", f"e{k}",
            "done", "") for k in range(100)
    ]
    with fixture([*old, *crowd(1, "done", 14, 150), *noted]) as (_repo, con):
        st = story_data.build(con, visit=VISIT)["strip"]
    kinds = [x["kind"] for x in st["items"]]
    assert (kinds.count("done"), kinds.count("event")) == (150, 48), kinds


def strip_text(text: str) -> list[str]:
    """What stands under `Then` in the strip, one item a line."""
    part: str = text.split("\n\n")[0].split("  Then ")[1].split("\n  Next ")[0]
    return [ln.strip() for ln in part.splitlines()]


@mock.patch.object(story_overview, "ITEMS_MAX", 200)
def test_strip_text_order() -> None:
    """What matters first, newest first inside each kind; the counts are those of
    everything, also of what the cut left out."""
    lines: list[str] = [
        *strip_lines(),
        add("2026-01-06T13:20", "T-5", "task", "one " + "word " * 30, "done", "S-2"),
        add("2026-01-06T13:21", "T-6", "task", "finished two", "done", "S-2"),
    ]
    with fixture(lines) as (_repo, con):
        s: dict[str, Any] = story_data.build(con, visit=VISIT)
        said: list[str] = strip_text(story_text.render_text(s))
    assert [x["id"] for x in s["strip"]["items"]][-2:] == ["T-5", "T-6"], "oldest first"
    assert " ".join(said[:2]).startswith(
        "of 17 changes: 1 release, 2 stages opened or closed, 2 decisions, 2 events "
        "noted, 2 dropped or put aside, 3 finished"), said
    assert [x.split()[3] for x in said if re.match(r"6 Jan 13:", x)] == [
        "T-2", "S-2", "S-1", "D-1", "D-2", "E-2", "T-3", "DB-1", "T-6", "T-5"], said
    assert said[-1].endswith(" word..."), said
    with fixture([  # one line each, also after long words in front of the title
        add("2026-01-06T13:00", "T-1", "task", "word " * 30, "done", ""),
        ev("2026-01-06T13:01", "set", "T-1", milestone="0.2.10+hotfix2"),
    ]) as (_repo, con):
        said = strip_text(story_text.render_text(story_data.build(con, visit=VISIT)))
    assert len(said) == 2 and said[1].endswith(" word..."), said
    many: list[str] = [
        add("2026-01-06T13:00", "D-1", "decision", "first of all", "done", ""),
        *(add(f"2026-01-06T{14 + k // 60}:{k % 60:02d}", f"T-{k + 1}", "task", f"t{k}",
              "done", "") for k in range(230)),
    ]
    with fixture(many) as (_repo, con):
        s = story_data.build(con, visit=VISIT)
    said = strip_text(story_text.render_text(s))
    assert said[0] == "of 231 changes: 1 decision, 230 finished", said
    assert said[1] == "12 of 200, what matters first (more: rk story --full):", said
    assert "D-1 decided: first of all" in said[2], said
    assert "T-230 finished" in said[3] and len(said) == 14, said
    full: list[str] = strip_text(story_text.render_text(s, full=True))
    assert full[1] == "200 of 200, what matters first:", full[1]
    assert len([x for x in full if " finished: " in x]) == 199, len(full)


def test_strip_without_visit() -> None:
    now: datetime.datetime = datetime.datetime.now().astimezone()

    def at(days: int) -> str:
        return (now - datetime.timedelta(days=days)).isoformat()[:16]

    with fixture([
        add(at(9), "T-1", "task", "long ago", "open", ""),
        add(at(6), "T-2", "task", "last week", "open", ""),
    ]) as (_repo, con):
        for visit in ("", "last tuesday"):
            s: dict[str, Any] = story_data.build(con, visit=visit)
            st: dict[str, Any] = s["strip"]
            assert st["known"] is False, st
            assert st["since"][:10] == at(7)[:10], st["since"]
            assert [x["id"] for x in st["items"]] == ["T-2"], st["items"]
            assert s == story_data.build(con, visit=visit), "two calls, one answer"
            text: str = story_text.render_text(s)
            assert text.startswith("The last seven days (") and (
                "no earlier visit is known" in text), text
        known: str = story_text.render_text(story_data.build(con, visit=VISIT))
        day: str = story_text.render_text(story_data.build(con, visit="2026-01-06"))
    assert re.match(r"Since your last visit \(6 Jan( \d{4})?, 12:00\)\n", known), known
    assert re.match(r"Since your last visit \(6 Jan( \d{4})?\)\n", day), day


def test_broken_visit_file() -> None:
    with tmpdir() as tmp:
        repo: Path = tmp / "repo"
        repo.mkdir()
        name: str = story_overview.visit_name(repo)
        assert re.fullmatch(r"visit-[0-9a-f]{16}\.json", name), name
        assert name == story_overview.visit_name(tmp / "repo" / ".." / "repo"), name
        assert name != story_overview.visit_name(tmp), name
        assert story_overview.last_visit(repo, tmp) == ""  # none
        file: Path = tmp / name
        file.write_text(json.dumps({"before": VISIT, "last": "x"}))
        assert story_overview.last_visit(repo, tmp) == VISIT
        now: datetime.datetime = datetime.datetime.now().astimezone()
        for minutes, had, over in ((29, {}, False), (31, {}, True), (-29, {}, False),
                                   (-90, {}, False), (-90, {"x": 1}, True)):
            last: str = (now - datetime.timedelta(minutes=minutes)).isoformat()
            file.write_text(json.dumps(
                {"before": VISIT, "last": last, "had": {last: 1} if had else {}}))
            # the newest visit counts once it is over, else the one before it
            assert story_overview.last_visit(repo, tmp) == (
                last if over else VISIT
            ), minutes
        for text in ("", "{", "[]", "3", '"x"', "{}", '{"before": 5}',
                     '{"before": ""}', '{"before": "yesterday"}', "[" * 100_000):
            file.write_text(text)
            assert story_overview.last_visit(repo, tmp) == "", text[:40]
        file.write_bytes(b"\xff\xfe")
        assert story_overview.last_visit(repo, tmp) == ""
        file.unlink()
        file.mkdir()
        assert story_overview.last_visit(repo, tmp) == ""


def test_strip_goes_by_what_was_here() -> None:
    """With the lines that were here at the visit, an item is new when its line is,
    whatever its date; one older than the visit says that it arrived since."""
    t: str = "2026-01-06T"
    old: list[str] = [
        add(t + "09:00", "T-1", "task", "the work", "open", ""),
        add(t + "12:30", "D-1", "decision", "dated ahead", "done", ""),
    ]
    new: list[str] = [
        add(t + "09:30", "D-2", "decision", "from the other computer", "done", ""),
        ev(t + "10:00", "set", "T-1", status="done", checked=""),
        add(t + "13:00", "D-3", "decision", "logged here", "done", ""),
    ]

    def items(visit: str, had: frozenset[str] | None) -> list[tuple[str, str]]:
        st: dict[str, Any] = story_data.build(con, visit=visit, had=had)["strip"]
        assert st["items_total"] == len(st["items"]) == sum(st["counts"].values())
        return [(x["id"], x["what"]) for x in st["items"]]

    with fixture(old) as (repo, _con):
        had: frozenset[str] = frozenset(story_overview.line_keys(repo))
    with fixture([old[0], *new, old[1]]) as (repo, con):  # a merge moves lines
        assert items(VISIT, had) == [
            ("D-2", "decided, arrived since"), ("T-1", "finished, arrived since"),
            ("D-3", "decided")], items(VISIT, had)
        d2: dict[str, Any] = story_data.build(
            con, visit=VISIT, had=had
        )["strip"]["items"][0]
        assert d2["ts"] == "2026-01-06T09:30:00+01:00", "its own date"
        text: str = story_text.render_text(story_data.build(con, visit=VISIT, had=had))
        assert "9:30 D-2 decided, arrived since: from the other" in text, text
        # nothing known of the lines: the time decides
        assert items(VISIT, None) == [("D-1", "decided"), ("D-3", "decided")]
        assert items(VISIT, frozenset(story_overview.line_keys(repo))) == []
        # the clock ran ahead at that visit: the lines still tell, the date does not
        ahead: str = "2999-01-01T00:00:00+01:00"
        assert items(ahead, had) == [
            ("D-2", "decided"), ("T-1", "finished"), ("D-3", "decided")]
        st: dict[str, Any] = story_data.build(con, visit=ahead, had=had)["strip"]
        assert (st["since"], st["known"]) == (ahead, True), st
        text = story_text.render_text(story_data.build(con, visit=ahead, had=had))
        assert text.startswith(
            "Since your last visit (dated ahead of this computer's clock)\n"), text
        assert story_data.build(con, visit=ahead)["strip"]["known"] is False, "no visit"
        # an index that numbers the lines by their times and not by their places
        order: list[int] = [
            r[0] for r in con.execute("SELECT line FROM events ORDER BY ts, line")]
        con.executemany("UPDATE events SET line = ? WHERE line = ?",
                        [(100 + k, n) for k, n in enumerate(order)])
        assert items(VISIT, had) == [
            ("D-2", "decided, arrived since"), ("T-1", "finished, arrived since"),
            ("D-3", "decided")], items(VISIT, had)


def test_a_new_line_is_found_under_its_new_number() -> None:
    """Two computers used D-1; the index calls the later one D-2, its line in the
    file still says D-1. D-3 came later too, dated the same second as the old D-1. A
    last line that is still being written counts for nothing."""
    t: str = "2026-01-06T09:"
    lines: list[str] = [
        add(t + "00", "D-1", "decision", "here", "done", ""),
        add(t + "30", "D-1", "decision", "there", "done", ""),
        add(t + "00", "D-3", "decision", "there, at the same time", "done", ""),
    ]
    rows: list[dict[str, Any]] = [
        {"line": k, "ts": json.loads(x)["ts"], "ev": "add", "id": f"D-{k}"}
        for k, x in enumerate(lines, 1)]
    with fixture(lines[:1]) as (repo, _con):
        had: frozenset[str] = frozenset(story_overview.line_keys(repo))
        with (repo / "pm" / "ledger.jsonl").open("a") as fh:
            fh.write("\n".join([*lines[1:], '{"ts": "2026-01-06T09:']))
        assert story_overview.new_lines(rows, repo, had) == {2, 3}
        assert story_overview.new_lines(rows, repo, frozenset()) == {1, 2, 3}


def test_release_stands_where_it_was_marked() -> None:
    """Decided at 11:24, marked 0.3.4 at 16:14: after a visit in between it is a
    release of 16:14, and the decision is not new."""
    t: str = "2026-01-06T"
    lines: list[str] = [
        add(t + "11:24", "D-1", "decision", "ship it", "done", ""),
        add(t + "11:25", "D-2", "decision", "ship that too", "done", "", imported=True),
        ev(t + "16:14", "set", "D-1", milestone="0.3.4"),
        ev(t + "16:15", "set", "D-2", milestone="0.3.5"),
    ]
    with fixture(lines[:2]) as (repo, _con):
        had: frozenset[str] = frozenset(story_overview.line_keys(repo))
    with fixture(lines) as (repo, con):
        for known in (None, had):
            s: dict[str, Any] = story_data.build(
                con, visit=t + "13:49:00+01:00", had=known
            )
            assert [(x["id"], x["what"], x["ts"][11:16]) for x in s["strip"]["items"]
                    ] == [("D-1", "released 0.3.4", "16:14"),
                          ("D-2", "released 0.3.5", "16:15")], s["strip"]["items"]
        assert "16:14 D-1 released 0.3.4: ship it" in story_text.render_text(s)
        late: dict[str, Any] = story_data.build(
            con, visit=t + "18:00:00+01:00", had=had)["strip"]
        assert [x["what"] for x in late["items"]] == [
            "released 0.3.4, arrived since", "released 0.3.5, arrived since"], late
        both: dict[str, Any] = story_data.build(
            con, visit=t + "09:00:00+01:00"
        )["strip"]
        assert [(x["id"], x["kind"]) for x in both["items"]] == [
            ("D-1", "decision"), ("D-1", "release"), ("D-2", "release")], both


def test_wild_dates() -> None:
    """A time no calendar here can hold is no time: no visit, no item, no error."""
    lines: list[str] = [
        add("2026-01-06T13:00", "D-1", "decision", "plain", "done", ""),
        add("2026-01-06T13:00", "D-2", "decision", "wild", "done", "").replace(
            "2026-01-06T13:00:00+01:00", "0001-01-01T00:00:00+14:00"),
    ]
    with fixture(lines) as (repo, con):
        for wild in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"):
            st: dict[str, Any] = story_data.build(con, visit=wild)["strip"]
            assert st["known"] is False and st["since"] != wild, st
            (repo / story_overview.visit_name(repo)).write_text(
                json.dumps({"before": wild})
            )
            assert story_overview.last_visit(repo, repo) == "", wild
        items: list[dict[str, Any]] = story_data.build(
            con, visit=VISIT
        )["strip"]["items"]
        assert [x["id"] for x in items] == ["D-1"], items


def test_lines_of_a_visit() -> None:
    """What the visit file says of the ledger's lines, by the time of a visit; None
    for an older file, another time and whatever is not whole."""
    with fixture(strip_lines()) as (repo, _con):
        keys: list[str] = story_overview.line_keys(repo)
        assert len(set(keys)) == len(strip_lines()) + 1, "one a line, one for the end"
        assert {len(k) for k in keys} == {kit_const.LINE_KEY}, keys
        file: Path = repo / story_overview.visit_name(repo)

        def then(d: object, visit: str = VISIT) -> frozenset[str] | None:
            file.write_text(json.dumps(d))
            got: frozenset[str] | None = story_overview.lines_then(repo, repo, visit)
            return got

        text: str = "".join(keys)
        d: dict[str, Any] = {"before": VISIT, "had": {VISIT: 3}, "lines": text}
        assert then(d) == frozenset(keys[:3]), then(d)
        assert then(d, "2026-01-07T12:00:00+01:00") is None
        assert then({**d, "had": {VISIT: 0}}) == frozenset()
        for bad in ({"before": VISIT}, [], {**d, "had": []}, {**d, "had": {VISIT: "3"}},
                    {**d, "had": {VISIT: 999}}, {**d, "had": {VISIT: -1}},
                    {**d, "had": {VISIT: True}}, {**d, "lines": 5},
                    {"had": {VISIT: 3}}):
            assert then(bad) is None, bad
        file.unlink()
        assert story_overview.lines_then(repo, repo, VISIT) is None
        plain: bytes = (repo / "pm" / "ledger.jsonl").read_bytes()
        (repo / "pm" / "ledger.jsonl").write_bytes(
            b"\xef\xbb\xbf" + plain.replace(b"\n", b"\r\n"))
        assert story_overview.line_keys(repo) == keys, "an editor's BOM and line ends"


def test_story_reads_the_visit_and_never_moves_it() -> None:
    """`rk story` uses the visit of the viewer, from the viewer's own folder."""
    assert story.STATE_DIR == load(
        "ledger.viewer.running", "ledger/viewer/running.py"
    ).STATE_DIR
    old: Path = story.STATE_DIR
    with fixture(strip_lines()) as (repo, _con):
        story.STATE_DIR = repo
        file: Path = repo / story_overview.visit_name(repo)
        text: str = json.dumps({"before": VISIT, "last": VISIT})
        file.write_text(text)
        out: io.StringIO = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                assert story.main(["--repo", str(repo)]) == 0
        finally:
            story.STATE_DIR = old
        assert out.getvalue().startswith("Since your last visit (6 Jan, 12:00)"), (
            out.getvalue())
        assert file.read_text() == text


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


def test_on_is_what_runs() -> None:
    """Running tasks and debts, the one changed last first, whatever a note says."""
    t: str = "2026-01-06T13:"
    lines: list[str] = [
        add("2025-12-01T09:00", "T-1", "task", "for weeks", "running", ""),
        add(t + "01", "T-2", "task", "second " * 60, "running", ""),
        add(t + "02", "DB-1", "debt", "a debt", "running", ""),
        add(t + "03", "T-3", "task", "finished", "done", ""),
        ev(t + "04", "set", "T-2", note="goes on"),
    ]
    ids, total, text = steps(lines, "work")
    assert (ids, total) == (
        [("T-2", "01-06T13:04"), ("DB-1", "01-06T13:02"), ("T-1", "12-01T09:00")], 3)
    assert "1 Dec 2025 09:00" in text and "more" not in text, text
    ids, total, text = steps(
        [*lines, add(t + "05", "T-4", "task", "new", "running", "")], "work")
    assert ([x for x, _ in ids], total) == (["T-4", "T-2", "DB-1"], 4)
    assert "+1 more" in text and "last finished" not in text, text


def test_on_without_running_is_what_finished_last() -> None:
    """In the order in which it was finished; a later note on it changes nothing."""
    t: str = "2026-01-06T13:"
    ids, total, text = steps([
        add(t + "00", "T-1", "task", "a", "open", ""),
        add(t + "01", "T-2", "task", "b", "done", ""),
        ev(t + "02", "set", "T-1", status="done"),
        ev(t + "03", "set", "T-2", note="more on it"),
        add(t + "04", "T-3", "task", "elsewhere", "done", "", imported=True),
        add(t + "05", "T-4", "task", "not needed", "dropped", ""),
    ], "work")
    assert (ids, total) == ([("T-1", "01-06T13:02"), ("T-2", "01-06T13:01")], 2)
    assert "last finished" in text, text


def test_next_is_staged_then_open() -> None:
    """What waits to land, then the open tasks; of both first those of every open stage,
    in the order of rk list; not the user's."""
    t: str = "2026-01-06T13:"
    loose: list[str] = [add(t + "00", "T-1", "task", "loose", "open", "")]
    assert steps(loose, "coming")[:2] == ([("T-1", "01-06T13:00")], 1)
    lines: list[str] = [
        *loose,
        add(t + "01", "S-1", "stage", "01-software-a", "open", ""),
        add(t + "01", "S-2", "stage", "02-software-b", "open", ""),
        add(t + "01", "S-3", "stage", "software-c", "planned", ""),
        add(t + "02", "T-2", "task", "in b", "open", "S-2"),
        add(t + "03", "T-3", "task", "in a", "open", "S-1"),
        add(t + "04", "T-4", "task", "yours", "open", "S-1", owner="user"),
        add(t + "05", "T-5", "task", "later", "open", "S-3"),
        add(t + "06", "T-6", "task", "built", "staged", "S-1"),
        add(t + "07", "DB-1", "debt", "open debt", "open", "S-1"),
    ]
    ids, total, text = steps(lines, "coming")
    assert ([x for x, _ in ids], total) == (["T-6", "T-2", "T-3", "T-1", "T-5"], 5)
    assert "T-6 waits to land" in text and "+2 more" in text, text
    assert "T-3" in text and "T-1" not in text, text
    ids, total, _ = steps([
        *lines,
        add(t + "08", "DB-2", "debt", "repaired", "staged", "S-1"),
        add(t + "08", "T-7", "task", "built outside", "staged", "S-3"),
        add(t + "08", "T-8", "task", "yours, built", "staged", "S-1", owner="user"),
    ], "coming")
    assert [x for x, _ in ids] == ["T-6", "DB-2", "T-7", "T-2", "T-3", "T-1", "T-5"]
    assert total == 7


def test_note_stands_until_work_changes() -> None:
    """An agent's note goes first while it is the newest; what else is added leaves it."""
    t: str = "2026-01-06T13:"
    lines: list[str] = [
        add(t + "00", "T-1", "task", "the work", "running", ""),
        add(t + "00", "T-2", "task", "the rest", "open", ""),
        add(t + "01", "E-1", "event", "stopped here", "done", "", next="ask first"),
        add(t + "02", "D-1", "decision", "a decision", "done", ""),
        add(t + "02", "T-3", "task", "brought in", "done", "", imported=True),
    ]
    debt: str = add(t + "03", "DB-1", "debt", "a new one", "open", "")
    assert make([*lines, debt])["strip"]["on"] == {}
    text: str = steps(lines, "work")[2]
    assert text.index("stopped here") < text.index("the work"), text
    assert "6 Jan 13:01" in text, text
    text = steps(lines, "coming")[2]
    assert text.index("ask first") < text.index("the rest"), text
    lines.append(ev(t + "03", "set", "T-1", note="goes on"))
    st: dict[str, Any] = make(lines)["strip"]
    assert (st["on"], st["next"]) == ({}, ""), st
    assert "stopped here" not in steps(lines, "work")[2]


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


def test_questions_put_off_are_counted() -> None:
    """The user's deferred entries wait for nobody, but the overview says that they are
    there: `nothing` only when there is none of them either."""
    with project() as (repo, rk):
        def said() -> tuple[int, str]:
            s: dict[str, Any] = built(repo)
            part: str = story_text.render_text(s).split("Needs you")[1].split("\n\n")[0]
            return s["strip"]["put_off"], " ".join(part.split())

        rk("add", "deferred", "for the lead", "--owner", "lead", "--desc", "d")
        assert said() == (0, "nothing"), said()
        rk("add", "deferred", "which name", "--owner", "user", "--desc", "d")
        where: str = "(rk list --type deferred --owner user)"
        assert said() == (1, f"1 question put off for later {where}"), said()
        rk("add", "deferred", "which colour", "--owner", "user", "--desc", "d")
        rk("add", "debt", "a check", "--owner", "user", "--desc", "d")
        assert said() == (
            2, "DB-1 a check: debt for you, open "
            f"and 2 questions put off for later {where}"), said()
        for eid in ("DF-2", "DF-3", "DB-1"):
            rk("drop", eid, "--note", "settled")
        assert said() == (0, "nothing"), said()


def chapter(s: dict[str, Any], sid: str) -> dict[str, Any]:
    c: dict[str, Any] = stage_of(s, sid)["chapter"]
    assert set(c) == {
        "why", "why_by", "why_from", "result", "checked", "unchecked", "again",
        "turns", "turns_picked", "dropped", "open", "to_do", "proof", "unrecorded",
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
        assert c["turns_picked"] is True and c["turns"] == [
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


def test_chapter_not_recorded_then() -> None:
    s: dict[str, Any] = make()  # an old ledger: no why, no result, no proof
    old: dict[str, Any] = chapter(s, "S-1")
    word: str = "not recorded then"
    assert (old["why"], old["why_by"], old["why_from"]) == (word, "", []), old
    assert (old["result"], old["checked"]) == ([], word), old
    assert (old["proof"], old["unrecorded"]) == ([0, 1], 1), old
    assert old["to_do"] == 0, old
    now: dict[str, Any] = chapter(s, "S-3")  # open: its result comes later
    assert (now["why"], now["result"], now["checked"]) == (word, [], ""), now
    plan: dict[str, Any] = chapter(s, "S-4")
    assert (plan["why"], plan["checked"]) == ("", ""), plan
    text: str = story_text.render_text(s)
    block: str = text.split("\nS-1 ")[1].split("\n\n")[0]
    assert word in block and "0 of" not in block, block
    assert "1 task finished, no check recorded\n" in block, block


def test_chapter_words_for_checks() -> None:
    def work(*proofs: str | None) -> str:
        """The line of S-1 with one finished task per proof; None: from before."""
        lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "a", "open", "")]
        for k, p in enumerate(proofs, 1):
            lines += [
                add("2026-01-05T09:01", f"T-{k}", "task", f"t{k}", "open", "S-1"),
                ev("2026-01-05T09:02", "set", f"T-{k}", status="done",
                   **({} if p is None else {"checked": p})),
            ]
        text: str = story_text.render_text(make(lines))
        return text.split("  So far ")[1].split("\n")[0].strip()

    assert work(None, None) == "2 tasks finished, no check recorded"
    assert work("ran it", None, "") == (
        "1 of 3 finished tasks checked, 1 without a record")
    assert work("ran it", "") == "1 of 2 finished tasks checked"
    assert work("ran it") == "1 of 1 finished task checked"


def test_check_again() -> None:
    with project() as (repo, rk):
        decide(rk, "start")
        decide(rk, "use A")
        stage(rk, "software-a", "S-1", "D-1")
        result(rk, repo, "S-1", "It starts (D-1)\nIt uses A (D-2)\n",
               "supported\nsupported\n")
        sign_off(rk, "S-1", "D-3")
        assert chapter(built(repo), "S-1")["again"] == []
        rk("supersede", "D-2", "use B", "--owner", "user", "--desc", "d", "--then",
           "nothing:said", "--because", "A is slow")
        s: dict[str, Any] = built(repo)
        want: list[str] = ["2. It uses A (D-2 superseded by D-4)"]
        assert chapter(s, "S-1")["again"] == want, chapter(s, "S-1")
        assert chapter(s, "S-1")["checked"] == "yes", "it was checked at the close"
        text: str = story_text.render_text(s)
        assert "check again" in text.lower() and want[0] in text, text
        with index_of(repo) as con:  # nobody says where the ledger is
            assert chapter(story_data.build(con), "S-1")["again"] == []


def test_turns_from_records() -> None:
    """Computed turns, in the order of their time. S-1 closed at 13:13: what was
    replaced, dropped or put aside later is none of its turns, and the time says so,
    not the place in the file (lines of a second computer come after it)."""
    at: str = "2026-01-06T13:12"
    lines: list[str] = strip_lines() + [
        add(at, "D-3", "decision", "pinned", "done", "S-1", pin=True),
        add(at, "D-4", "decision", "plain", "done", "S-1"),
        add(at, "D-5", "decision", "by mistake", "done", "S-1"),
        ev(at, "set", "D-5", status="dropped", reason="no"),
        add(at, "T-5", "task", "waits", "open", "S-1"),
        ev(at, "set", "T-5", status="shelved", reason="later"),
        add(at, "D-6", "decision", "newer", "done", "S-2", supersedes="D-3"),
        ev(at, "set", "D-3", status="superseded", superseded_by="D-6"),
        add(at, "D-7", "decision", "still holds", "done", "S-1", pin=True),
        ev("2026-01-06T14:00", "set", "S-1", milestone="2.0"),
        # after the close
        add(at, "T-6", "task", "left open", "open", "S-1"),
        ev("2026-01-06T14:01", "set", "T-6", status="dropped", reason="no"),
        add(at, "T-7", "task", "left open too", "open", "S-1"),
        ev("2026-01-06T14:02", "set", "T-7", status="shelved", reason="later"),
        add(at, "D-8", "decision", "held for long", "done", "S-1", pin=True),
        add("2026-01-06T14:03", "D-9", "decision", "newest", "done", "S-2",
            supersedes="D-8"),
        ev("2026-01-06T14:03", "set", "D-8", status="superseded", superseded_by="D-9"),
    ]
    with fixture(lines) as (_repo, con):
        c: dict[str, Any] = chapter(story_data.build(con), "S-1")
    assert c["turns_picked"] is False, c
    assert [(x["id"], x["how"]) for x in c["turns"]] == [
        ("D-1", "replaced by D-2"), ("T-2", "released 1.0"), ("T-3", "dropped"),
        ("T-5", "put aside"), ("D-3", "replaced by D-6"), ("D-7", "pinned"),
        ("S-1", "released 2.0"),
    ], c["turns"]
    assert {"T-6", "T-7"} <= {x["id"] for x in c["dropped"]}, c["dropped"]
    many: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "a", "open", "")] + [
        add(f"2026-01-05T09:{k:02d}", f"D-{k}", "decision", f"d{k}", "done", "S-1",
            pin=True) for k in range(1, 10)]
    turns: list[dict[str, Any]] = chapter(make(many), "S-1")["turns"]
    assert [x["id"] for x in turns] == [f"D-{k}" for k in range(3, 10)], turns
    assert {x["how"] for x in turns} == {"pinned"}, turns


def test_dropped_stage() -> None:
    why: str = "merged into S-9, " + "a long reason " * 12 + "and its end"
    lines: list[str] = [
        add("2026-01-05T09:00", "S-1", "stage", "software-a", "planned", ""),
        ev("2026-01-06T09:00", "set", "S-1", status="dropped", reason=why),
        add("2026-01-05T09:00", "S-2", "stage", "software-b", "planned", ""),
        ev("2026-01-06T09:00", "set", "S-2", status="shelved", reason="not now"),
    ]
    s: dict[str, Any] = make(lines)
    c: dict[str, Any] = chapter(s, "S-1")
    assert c["result"] == [{"text": why, "ids": [], "verdict": ""}], c  # all of it
    assert (c["checked"], c["why"]) == ("", ""), c
    assert chapter(s, "S-2")["result"][0]["text"] == "not now", s
    text: str = story_text.render_text(s)
    assert "dropped 6 Jan" in text and "put aside 6 Jan" in text, text
    assert "not recorded then" not in text and "not checked" not in text, text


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
        assert (old["state"], old["gaps"]) == ("replaced by D-6", []), old
        rk("drop", "T-5", "--note", "no")
        assert row_of(thread_of(repo, "S-1"), "")["gaps"] == [], "nobody's any more"
    with fixture() as (repo, _con):  # an old ledger: a missing text is no gap
        t = thread_of(repo, "S-1")
        assert all(not r["gaps"] for r in t["rows"]), t["rows"]
        d1: dict[str, Any] = row_of(t, "D-1")
        assert (d1["because"], d1["state"]) == (
            "not recorded then", "replaced by D-3"), d1
        assert [w["proof"] for w in d1["work"]] == ["not recorded then", ""], d1
        said: list[str] = story_text.render_thread(t)  # once, not on every line
        assert "\n".join(said).count("not recorded then") == 1, said
        assert "the check of 1 finished task" in said[-1], said


def test_thread_last_line_says_what_the_page_says() -> None:
    """The words and numbers of the viewer's own test (overview.test.ts)."""
    old: str = "not recorded then"

    def row(did: str, because: str, state: str, *proofs: str) -> dict[str, Any]:
        decision: dict[str, str] = {
            "id": did, "title": "t", "type": "decision", "by": "user", "stage": "S-1"}
        return {
            "decision": decision if did else {}, "because": because, "then": "",
            "state": state, "gaps": [], "work": [
                {"id": f"T-{k}", "title": "w", "status": "done", "by": "a",
                 "commits": [], "files": 0, "proof": p, "via": ""}
                for k, p in enumerate(proofs, 1)]}

    def last(*rows: dict[str, Any]) -> str:
        return story_text.render_thread({
            "stage": "S-1", "origin": [], "rows": list(rows), "silent": [], "rest": [],
            "commits": [], "why": ""})[-1].strip()

    assert last(
        row("D-1", old, old, old, "120 passed"),
        row("D-2", old, "carried out", "done, not checked"),
    ) == ("not recorded then: the reason of 2 decisions, what followed from "
          "1 decision, the check of 1 finished task")
    assert last(row("", "", "", old)) == (
        "not recorded then: the check of 1 finished task")
    assert old not in last(row("D-1", "a reason", "carried out"))


def test_thread_work_once() -> None:
    """`then` before a link, a link before the reason of a linked task; a debt and an
    event are a reason; nothing stands twice."""
    with project() as (repo, rk):
        decide(rk, "start")
        stage(rk, "software-a", "S-1", "D-1")
        task(rk, "named by two")  # T-1
        decide(rk, "first", then="T-1")  # D-2
        decide(rk, "second", then="T-1")  # D-3
        rk("add", "debt", "a debt", "--desc", "d")  # DB-1
        rk("add", "event", "it was said")  # E-1
        rk("add", "event", "not so")  # E-2
        rk("drop", "E-2", "--note", "by mistake")
        task(rk, "links two", "--link", "D-3,D-2")  # T-2: the first of the ledger
        task(rk, "links work", "--link", "T-2")  # T-3
        task(rk, "links that", "--link", "T-3")  # T-4: two steps away
        task(rk, "for the debt", "--link", "DB-1")  # T-5
        task(rk, "for the event", "--link", "E-1,E-2")  # T-6
        task(rk, "no reason", "--link", "E-2")  # T-7: a dropped event is none
        task(rk, "debt or rule", "--link", "DB-1,D-2")  # T-8: the decision
        task(rk, "in a circle", "--link", "T-7")  # T-9
        rk("set", "T-7", "--link", "T-9")
        rk("add", "event", "it names one", "--link", "T-9")  # E-3
        t: dict[str, Any] = thread_of(repo, "S-1")
        assert [r["decision"].get("id", "") for r in t["rows"]] == [
            "D-2", "D-3", "DB-1", "E-1", "E-3"], t["rows"]
        assert works(row_of(t, "D-2")) == [
            ("T-1", ""), ("T-2", ""), ("T-3", "T-2"), ("T-4", "T-3"), ("T-8", "")], t
        assert works(row_of(t, "D-3")) == [], t
        assert works(row_of(t, "DB-1")) == [("T-5", "")], t
        assert works(row_of(t, "E-1")) == [("T-6", "")], t
        assert works(row_of(t, "E-3")) == [("T-7", "T-9"), ("T-9", "")], t
        debt, event = row_of(t, "DB-1"), row_of(t, "E-1")
        assert (debt["decision"]["type"], debt["state"], debt["because"]) == (
            "debt", "open", ""), debt
        assert (event["decision"]["type"], event["state"]) == ("event", ""), event
        everything: list[str] = [w["id"] for r in t["rows"] for w in r["work"]]
        assert len(everything) == len(set(everything)) == 9, everything
        # what follows elsewhere stands here too: the state hangs on it
        rk("add", "stage", "software-b", "--desc", "d")
        task(rk, "elsewhere", "--stage", "S-2")  # T-10
        decide(rk, "goes over", then="T-10,S-2")
        row: dict[str, Any] = row_of(thread_of(repo, "S-1"), "D-4")
        assert works(row) == [("T-10", ""), ("S-2", "")], row
        assert [w["status"] for w in row["work"]] == ["planned", "planned"], row
        # and a decision of another stage is the reason there
        there: dict[str, Any] = thread_of(repo, "S-2")
        assert row_of(there, "D-4")["decision"]["stage"] == "S-1", there


def test_thread_silent() -> None:
    lines: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "a", "open", "")] + [
        add("2026-01-05T09:01", f"D-{k}", "decision", f"d{k}", "done", "S-1")
        for k in range(1, 301)]
    lines += [
        add("2026-01-05T09:02", "T-1", "task", "work", "open", "S-1", links=["D-7"]),
        add("2026-01-05T09:03", "D-301", "decision", "d301", "done", "S-1",
            then="nothing: a word", because="b"),
        add("2026-01-05T09:04", "D-302", "decision", "mistake", "dropped", "S-1"),
    ]
    with fixture(lines) as (repo, _con):
        t: dict[str, Any] = thread_of(repo, "S-1")
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["--repo", str(repo), "--stage", "S-1"]) == 0
    assert [r["decision"]["id"] for r in t["rows"]] == ["D-7", "D-301"], t["rows"]
    assert len(t["silent"]) == 299 and t["silent"][0] == {"id": "D-1", "title": "d1"}
    assert "D-302" not in [x["id"] for x in t["silent"]]
    assert "299 decisions" in out.getvalue(), out.getvalue()
    assert len(out.getvalue().splitlines()) < 40, out.getvalue()


def test_thread_commits() -> None:
    """What git has now; a recorded hash that is gone says so; without git the
    recorded ones stand unmarked."""
    with project() as (repo, rk):
        decide(rk, "start")
        for k in range(1, 5):
            task(rk, f"work {k}", "--link", "D-1")
        with (repo / "pm" / "ledger.jsonl").open("a") as fh:
            fh.write(ev("2027-01-01T09:00", "set", "T-3", commits=["abc1234"]) + "\n")
        bare: dict[str, Any] = thread_of(repo, "")
        assert row_of(bare, "D-1")["work"][2]["commits"] == [
            {"short": "abc1234", "date": "", "subject": "", "mark": ""}], bare
        assert bare["commits"] == [], bare
        git(repo, "init", "-q", "-b", "main")
        (repo / "pm" / "config.json").write_text(
            '{"trail_since": "2026-01-01T00:00:00+01:00"}')
        one: str = commit(repo, "first\n\nTask: T-1")
        two: str = commit(repo, "second\n\nTask: T-1, T-2")
        lost: str = commit(repo, "nobody's")
        t: dict[str, Any] = thread_of(repo, "")
        work: list[dict[str, Any]] = row_of(t, "D-1")["work"]
        assert [[c["short"] for c in w["commits"]] for w in work] == [
            [one, two], [two], ["abc1234"], []], work
        assert [c["mark"] for w in work for c in w["commits"]] == [
            "", "", "", "not in git now"], work
        assert work[0]["commits"][0]["subject"] == "first", work
        (alone,) = t["commits"]  # the same shape as in a piece of work
        assert set(alone) == set(work[0]["commits"][0]), alone
        assert (alone["short"], alone["subject"], alone["mark"]) == (
            lost, "nobody's", ""), alone
        text: str = "\n".join(story_text.render_thread(t))
        assert "abc1234 not in git now" in text and lost in text, text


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
        gone: str = commit(repo, "rewritten since")
        rk("close", "T-4", "--note", "n", "--desc", "d", "--commit", gone)
        git(repo, "switch", "-q", "main")
        git(repo, "branch", "-q", "-D", "gone")  # git still has the object for a while

        def marks(t: dict[str, Any]) -> list[dict[str, str]]:
            return [  # two commits of one second have no order
                {c["short"]: c["mark"] for c in w["commits"]}
                for w in row_of(t, "D-1")["work"]
            ]

        t: dict[str, Any] = thread_of(repo, "")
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


def test_thread_commits_of_a_project_in_a_subfolder() -> None:
    """A commit on the base branch that touches nothing in the project's folder."""
    with project() as (repo, rk):
        task(rk, "the work")
        top: Path = repo.parent
        git(top, "init", "-q", "-b", "main")
        there: str = commit(top, "beside the project")
        with (repo / "pm" / "ledger.jsonl").open("a") as fh:
            fh.write(ev("2027-01-01T09:00", "set", "T-1", commits=[there]) + "\n")
        (w,) = row_of(thread_of(repo, ""), "")["work"]
        assert [(c["short"], c["mark"]) for c in w["commits"]] == [(there, "")], w


def test_thread_says_that_commits_were_not_judged() -> None:
    """Where nobody looked for commits without a task, `why` says so."""
    with project() as (repo, rk):
        decide(rk, "start")
        stage(rk, "software-a", "S-1", "D-1")
        said: str = "commits were not judged: "

        def why(sid: str) -> str:
            t: dict[str, Any] = thread_of(repo, sid)
            text: str = "\n".join(story_text.render_thread(t))
            assert (said in text) == bool(t["why"]), text
            assert not t["why"] or said + t["why"] in text, text
            return str(t["why"])

        assert "not a git repo" in why("") and "not a git repo" in why("S-1")
        git(repo, "init", "-q", "-b", "master")
        commit(repo, "nobody's")
        assert "git has no branch main here" in why("S-1"), why("S-1")
        assert "not started here" in why(""), why("")
        git(repo, "branch", "-q", "-m", "master", "main")
        assert why("S-1") == "", "a stage counts what is older than the hook too"
        assert "not started here" in why(""), why("")
        (repo / "pm" / "config.json").write_text(
            '{"trail_since": "2026-01-01T00:00:00+01:00"}')
        assert why("") == "", why("")
        assert [c["subject"] for c in thread_of(repo, "")["commits"]] == ["nobody's"]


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
        s: dict[str, Any] = story_data.build(con)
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
        text = story_text.render_text(story_data.build(con))
        said = "\n".join(story_text.render_thread(thread_of(repo, "S-1")))
    assert "4 tasks and 25 debts finished, no check recorded for the tasks\n" in text
    assert "25 debts finished, in no line above: DB-1, " in said, said
    assert "DB-10 +15" in said and "DB-11" not in said, said


def test_outside_a_stage() -> None:
    with fixture() as (repo, _con):
        with (repo / "pm" / "ledger.jsonl").open("a") as fh:
            for ln in (
                add("2026-03-06T09:00", "D-5", "decision", "alone", "done", ""),
                add("2026-03-06T09:01", "D-6", "decision", "with work", "done", ""),
                add("2026-03-06T09:02", "T-6", "task", "its work", "open", "",
                    links=["D-6"]),
            ):
                fh.write(ln + "\n")
        t: dict[str, Any] = thread_of(repo, "")
        assert (t["stage"], t["origin"], t["commits"]) == ("", [], []), t
        assert [r["decision"]["id"] for r in t["rows"]] == ["D-6"], t["rows"]
        assert t["silent"] == [{"id": "D-5", "title": "alone"}], t["silent"]
        text: str = story_text.render_text(built(repo))
        assert "outside a stage: 4 entries" in text, text
        for sid in ("S-99", "T-1"):
            try:
                thread_of(repo, sid)
                raise AssertionError(f"{sid} has a thread")
            except KeyError as e:
                assert e.args == (sid,), e


def test_light_mode_story() -> None:
    """No stage, and an empty ledger: the strip and what stands outside a stage."""
    with project() as (repo, rk):
        s: dict[str, Any] = built(repo)
        assert s["stages"] == [] and s["strip"]["items"] == [], s
        assert "outside a stage" not in story_text.render_text(s)
        assert "<h2>" in story_page.render_html(s)
        decide(rk, "start")
        task(rk, "the work", "--link", "D-1")
        rk("close", "T-1", "--note", "n", "--desc", "d")
        s = built(repo)
        assert [x["what"] for x in s["strip"]["items"]] == [
            "decided", "added", "finished"], s["strip"]
        text: str = story_text.render_text(s)
        assert "outside a stage: 2 entries" in text and "D-1" in text, text
        assert works(row_of(thread_of(repo, ""), "D-1")) == [("T-1", "")]
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            for form in ("text", "json", "html"):
                assert story.main(["--repo", str(repo), "--format", form]) == 0
            assert story.main(["--repo", str(repo), "--full"]) == 0


def test_own_event_type() -> None:
    """A project with its own type `event`: an entry like any other, no note of what
    we were on, no reason of a task."""
    lines: list[str] = [
        add("2026-01-06T13:00", "E-1", "event", "a concert", "open", "", next="x"),
        add("2026-01-06T13:01", "T-1", "task", "sell tickets", "open", "",
            links=["E-1"]),
        ev("2026-01-06T13:02", "set", "E-1", status="done", pin=True),
    ]
    with fixture(lines) as (repo, con):
        (repo / "pm" / "kinds").mkdir()
        (repo / "pm" / "kinds" / "k.md").write_text("<!-- rk:type event E -->\n")
        st: dict[str, Any] = story_data.build(con, visit=VISIT)["strip"]
        assert [(x["id"], x["kind"], x["what"], x["shown"]) for x in st["items"]] == [
            ("T-1", "other", "added", False), ("E-1", "other", "finished", False),
        ], st["items"]
        assert (st["on"], st["next"]) == ({}, ""), st
        assert works(row_of(thread_of(repo, ""), "")) == [("T-1", "")]


ID_IN_TEXT: re.Pattern[str] = re.compile(r"\b(?:T|D|DB|DF|S|E|H|F)-[1-9][0-9]*\b")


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


def test_story_text_matches_data() -> None:
    """The text and the page say nothing that the data do not hold."""
    with project() as (repo, rk):
        every_part(repo, rk)
        s: dict[str, Any] = built(repo, visit=VISIT)
        threads: list[dict[str, Any]] = [thread_of(repo, x) for x in ("S-1", "S-2")]
        have: set[str] = set(ID_IN_TEXT.findall(json.dumps([s, threads])))
        one: dict[str, Any] = built(repo, stage="S-1")
        for text in (
            story_text.render_text(s), story_text.render_text(s, True, threads),
            story_text.render_text(one, False, threads[:1]), story_page.render_html(s),
        ):
            said: set[str] = set(ID_IN_TEXT.findall(text))
            assert said and said <= have, said - have
        text = story_text.render_text(s)
        for x in ("Since your last visit", "You were on", "the overview (E-1)",
                  "Next", "look at it", "Needs you", "for you", "Why", "Result",
                  "a new laptop", "check again", "released 1.0"):
            assert x.lower() in text.lower(), (x, text)
        # a release is a finished task too, and stands in the strip once
        happened: str = text.split("\n  Then ")[1].split("\n  Next ")[0]
        assert happened.count("carry it out") == 1, text
        full: str = story_text.render_text(s, True, threads)
        assert "nobody asked" in full and "no reason" in full, full
        assert "\nS-1 01-software-a (" in full, "what it printed before"
        assert "\nS-1 01-software-a (" not in text, text
        page: str = story_page.render_html(s)
        assert page.index('id="overview"') < page.index('id="chapters"') < (
            page.index('id="now"')), "above today's blocks"
        assert 'id="chapter-S-1"' in page and "look at it" in page, page


def test_overview_escapes_hostile_strings() -> None:
    evil: str = '"><img src=x onerror=alert(1)>'
    with project() as (repo, rk):
        decide(rk, evil)
        rk("add", "stage", "software-a", "--desc", "d")
        rk("stage-open", "S-1", "--why", evil, "--why-by", "agent", "--from", "D-1")
        task(rk, evil, "--owner", "user")
        rk("add", "event", evil, "--next", evil)
        result(rk, repo, "S-1", f"{evil} (D-1)\n", f"wrong: {evil}\n")
        rk("set", "S-1", "--correction", evil)
        rk("drop", "T-1", "--note", evil)
        s: dict[str, Any] = built(repo)
    page: str = story_page.render_html(s)
    assert "<img" not in page and "&lt;img" in page, page
    assert "written by the agent" in page, page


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
        assert "no entry names this path" in said("abc12"), "too short for a commit"
        (repo / gap).write_text("x")  # a file named like that commit
        rk("set", "T-2", "--ref", gap)
        assert "NAMED BY  T-2" in said(gap), said(gap)


def test_story_runs_no_git() -> None:
    """The page and the text load without git; a thread asks it."""
    real: Callable[..., Any] = ledger_git._git_run
    asked: list[object] = []

    def spy(
        *a: object, **kw: object
    ) -> subprocess.CompletedProcess[bytes] | None:
        asked.append(a)
        return real(*a, **kw)

    with project() as (repo, rk):
        every_part(repo, rk)
        git(repo, "init", "-q", "-b", "main")
        out: io.StringIO = io.StringIO()
        ledger_git._git_run = spy
        try:
            with contextlib.redirect_stdout(out):
                for form in ("text", "json", "html"):
                    assert story.main(["--repo", str(repo), "--format", form]) == 0
                assert asked == [], asked
                assert story.main(["--repo", str(repo), "--stage", "S-1"]) == 0
            assert asked, "control: the thread asks git"
        finally:
            ledger_git._git_run = real


def test_build_while_another_session_logs() -> None:
    """An entry logged between two reads of the index: the story shows the state of
    its first read, and the next one has the entry."""
    with fixture() as (repo, con):
        rkindex: ModuleType = load("ledger.search.index", "ledger/search/index.py")
        real: Callable[..., Any] = story_data.all_rows
        logged: list[str] = []

        def slow(c: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
            out: Any = real(c, sql)
            if "FROM entries ORDER BY first_line" in sql and not logged:
                logged.append(add("2026-03-06T09:00", "T-6", "task", "from elsewhere",
                                  "open", "S-3", desc="d"))
                with (repo / "pm" / "ledger.jsonl").open("a") as fh:
                    fh.write(logged[0] + "\n")
                rkindex.open_index(repo).close()
            return out

        with mock.patch.object(story_data, "all_rows", slow):
            first: dict[str, Any] = story_data.build(con, repo=repo)
        assert logged and "from elsewhere" not in json.dumps(first)
        assert not con.in_transaction
        assert "from elsewhere" in json.dumps(story_data.build(con, repo=repo))


def test_trace_path_however_it_is_written() -> None:
    with fixture(trace_lines()) as (repo, con):
        link: Path = repo.parent / "link"  # as /tmp on macOS
        ways: list[str] = [
            "src/../src/store.py", "src//store.py", "src\\store.py", "src/store.py:3",
            str(repo / "src" / "store.py"),
            str(repo / "pm" / "worktrees" / "T-9" / "src" / "store.py"),
        ]
        if os.name == "posix":  # Windows asks for a right to make a link
            link.symlink_to(repo)
            ways.append(str(link / "src" / "store.py"))
        for path in ways:
            tr: dict[str, Any] = trace_mod.trace(con, path, repo=repo)
            assert tr["root"] == "src/store.py", (path, tr["root"])
            assert tr["head"]["named_by"] == 2, (path, tr["head"])
        for path in ("elsewhere/src/store.py", "../src/store.py", "store.py"):
            assert trace_mod.trace(con, path, repo=repo)["nodes"] == [], path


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
