#!/usr/bin/env python3
"""Tests for story.py (rk story). Run: python3 -I test_story.py (PASS/FAIL per test).

The story reads the derived index (rkindex.py), so every test builds a temp repo
from an invented ledger and points RK_INDEX_DIR at a temp dir."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable, Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import Any


def load(name: str, file: str) -> ModuleType:
    """`file` next to this one: -I drops the script dir from sys.path; it hands
    itself to a module with a LOAD list, as rk.py's loader does (DB-199, DB-213)."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(file)
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    lst: object = getattr(mod, "LOAD", None)
    if isinstance(lst, list):
        lst[:] = [load]
    return mod


story: ModuleType = load("rk_story", "story.py")
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # hermetic: no claims
os.environ.pop("RK_SESSION_ID", None)  # read first by the core (arch1-r6 I6)
os.environ.pop("CODEX_THREAD_ID", None)  # a Codex shell sets it; read by the core
os.environ.pop("OPENCODE_SESSION_ID", None)  # an opencode shell sets it; same
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; rk looks the id up
os.environ.pop("RK_VIBE_PID", None)

SID: str = "aaaaaaaa-1111-2222-3333-444444444444"
SID2: str = "bbbbbbbb-1111-2222-3333-444444444444"


def ev(
    ts: str, kind: str, eid: str, who: str = "lead", sid: str = SID, **f: Any
) -> str:
    """One ledger line; `ts` is `YYYY-MM-DDTHH:MM`."""
    obj: dict[str, Any] = {
        "ts": ts + ":00+01:00", "who": who, "ev": kind, "id": eid, "f": f,
        "kit": "0.2.10", "sid": sid,
    }
    return json.dumps(obj)


def add(
    ts: str, eid: str, typ: str, title: str, status: str, stage: str,
    owner: str = "lead", **f: Any,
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
        rkindex: ModuleType = load("rk_index", "rkindex.py")
        con: Any = rkindex.open_index(repo)
        try:
            yield repo, con
        finally:
            con.close()


def make(
    lines: list[str] | None = None, stage: str = "", since: str = ""
) -> dict[str, Any]:
    """story.build over a temp repo made from `lines` (the standard fixture)."""
    with fixture(lines) as (_repo, con):
        return story.build(con, stage, since)


def stage_of(s: dict[str, Any], sid: str) -> dict[str, Any]:
    (one,) = [x for x in s["stages"] if x["id"] == sid]
    return one


def test_build_shape() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story.build(con)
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
        s: dict[str, Any] = story.build(con)
        assert stage_of(s, "S-1")["by_type"] == {
            "EV": 2, "T": 2, "D": 1, "DB": 1, "E": 1}, s
        assert s["unstaged"]["by_type"] == {"DF": 1, "E": 1, "EV": 1}, s
        # a broken kind file costs the story nothing: rk's own prefixes
        kind.write_text("<!-- rk:type Bad -->\n")
        assert stage_of(story.build(con), "S-1")["by_type"]["D"] == 1


def test_stage_digest() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story.build(con)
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
        s: dict[str, Any] = story.build(con)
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


def test_stage_and_since_filters() -> None:
    with fixture() as (_repo, con):
        one: dict[str, Any] = story.build(con, stage="S-2")
        none: dict[str, Any] = story.build(con, stage="S-99")
        late: dict[str, Any] = story.build(con, since="2026-03-01")
        mid: dict[str, Any] = story.build(con, since="2026-02-10")
    assert [x["id"] for x in one["stages"]] == ["S-2"], one["stages"]
    assert none["stages"] == [], none["stages"]
    # an open or planned stage stays; a closed one needs activity on or after
    assert [x["id"] for x in late["stages"]] == ["S-3", "S-4"], late["stages"]
    assert [x["id"] for x in mid["stages"]] == ["S-2", "S-3", "S-4"], mid["stages"]


def test_text_first_lines_frozen() -> None:  # R21
    with fixture() as (_repo, con):
        text: str = story.render_text(story.build(con))
    lines: list[str] = text.splitlines()
    firsts: list[str] = [ln for ln in lines if re.match(r"S-\d+ ", ln)]
    assert firsts == [
        "S-1 01-software-core (2026-01-05 .. 2026-01-20, done) "
        "5 entries: 2 D, 2 T, 1 DB",
        "S-2 02-software-api (2026-02-01 .. 2026-02-10, done) 2 entries: 1 D, 1 T",
        "S-3 03-software-viewer (2026-03-02 .., open, claimed aaaaaaaa) "
        "3 entries: 2 T, 1 D",
        "S-4 software-later (planned)",
    ], firsts
    assert all(len(ln) <= 160 for ln in lines), max(lines, key=len)
    assert "no stage: 1 entries" in text and "unstaged" not in text, text
    assert "rk show" in text, text  # how to read an entry


def test_text_indented_lines() -> None:
    with fixture() as (_repo, con):
        text: str = story.render_text(story.build(con), full=True)
    lines: list[str] = text.splitlines()
    i: int = [n for n, ln in enumerate(lines) if ln.startswith("S-1 ")][0]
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
        s: dict[str, Any] = story.build(con)
        text: str = story.render_text(s)
    assert len(s["stages"]) == 30
    firsts: list[str] = [ln for ln in text.splitlines() if re.match(r"S-\d+ ", ln)]
    assert len(firsts) == 30, firsts
    assert len(text.splitlines()) < 30 * 4, len(text.splitlines())  # folded
    full: int = len(story.render_text(s, full=True).splitlines())
    assert full > len(text.splitlines()), (full, len(text.splitlines()))


def test_json_is_one_line_and_matches_build() -> None:
    with fixture() as (repo, con):
        built: dict[str, Any] = story.build(con)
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
        page: str = story.render_html(story.build(con))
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
        s: dict[str, Any] = story.build(con)
    s2: dict[str, Any] = stage_of(s, "S-2")
    assert (s2["status"], s2["entries"], s2["reason"]) == (
        "dropped", 0, "merged into S-1 (D-1)"), s2
    text: str = story.render_text(s)
    assert "  ended: merged into S-1 (D-1)" in text, text
    page: str = story.render_html(s)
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
        s: dict[str, Any] = story.build(con)
    page: str = story.render_html(s)
    assert "<img" not in page, "unescaped markup"
    assert "&lt;img" in page, "escaped markup"
    assert "<img" not in story.render_html(s, app_links=False)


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

    sizes: list[int] = []
    for n_stages, per in ((6, 100), (12, 500)):  # 600 and 6000 entries
        with fixture(many(n_stages, per)) as (_repo, con):
            t0: float = time.perf_counter()
            s: dict[str, Any] = story.build(con)
            page: str = story.render_html(s)
            took: float = time.perf_counter() - t0
        assert s["project"]["entries"] >= n_stages * per, s["project"]
        assert took < 5.0, took
        for k in range(1, n_stages + 1):
            assert f'id="stage-S-{k}"' in page, f"stage S-{k}"
        sizes.append(len(page))
    assert sizes[1] < 150_000, sizes  # 6000 entries, 12 stages
    assert sizes[1] < sizes[0] * 5, sizes  # capped lists: not linear in entries


def test_build_does_not_touch_the_ledger() -> None:
    with fixture() as (repo, con):
        path: Path = repo / "pm" / "ledger.jsonl"
        before: str = hashlib.sha256(path.read_bytes()).hexdigest()
        story.render_html(story.build(con))
        story.render_text(story.build(con))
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


def test_releases_from_milestone() -> None:
    """R-17 / I-7: an entry with a `milestone` is a release; newest first, name,
    date, id, stage; what happened since the newest."""
    with fixture(release_lines()) as (_repo, con):
        s: dict[str, Any] = story.build(con)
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
    lines: list[str] = story.render_text(s).splitlines()
    assert lines[0].startswith("story: "), lines[0]  # the line right under it:
    assert lines[1] == (
        "releases: 0.2.10 2026-03-02 (S-3) | 0.2.9 2026-02-02 (D-3); "
        "since 0.2.10: 2 done, 3 decisions"
    ), lines[:3]
    full: str = story.render_text(s, full=True)
    block: str = full.split("S-2 ")[1].split("\nS-")[0]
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
        s: dict[str, Any] = story.build(con)
    assert [(r["name"], r["date"], r["id"]) for r in s["releases"]] == [
        ("2.0", "2026-01-03", "D-1"), ("1.0", "2026-01-01", "T-1"),
    ], s["releases"]
    # after the newest release (2.0, the line of D-1's add): T-2 and T-3 went done
    assert s["since_release"] == {"name": "2.0", "done": 2, "decisions": 0}, s
    text: str = story.render_text(s)
    assert "releases: 2.0 2026-01-03 (D-1) | 1.0 2026-01-01 (T-1); since 2.0: " in (
        text), text
    # the stage's only status event is its add: that is its date
    odd: list[str] = [
        add("2026-02-01T09:00", "S-1", "stage", "01-software-x", "open", ""),
        ev("2026-02-09T09:00", "set", "S-1", milestone="3.0"),
    ]
    with fixture(odd) as (_repo, con):
        s2: dict[str, Any] = story.build(con)
    assert s2["releases"][0]["date"] == "2026-02-01", s2["releases"]


def test_no_release_marked() -> None:
    with fixture() as (_repo, con):
        s: dict[str, Any] = story.build(con)
    assert s["releases"] == [] and s["since_release"] == {}, s["releases"]
    line: str = story.render_text(s).splitlines()[1]
    assert line == "releases: none marked (rk set <ID> --milestone <name>)", line
    page: str = story.render_html(s)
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
        s: dict[str, Any] = story.build(con)
    assert [r["name"] for r in s["releases"]] == [
        "0.6.0", "0.5.0", "0.4.0", "0.3.0", "0.2.0", "0.1.0"], s["releases"]
    assert [r["id"] for r in s["releases"]][-1] == "T-1", s["releases"]
    line: str = story.render_text(s).splitlines()[1]
    assert line.count(" | ") == 4 and "+2: rk story --all" in line, line
    assert "0.3.0 2026-01-03 (T-3)" in line and "0.2.0" not in line, line
    full: str = story.render_text(s, full=True).splitlines()[1]
    assert "0.1.0 2026-01-01 (T-1)" in full and "+2" not in full, full


def test_html_releases_strip_and_stage_marker() -> None:
    with fixture(release_lines()) as (_repo, con):
        s: dict[str, Any] = story.build(con)
    page: str = story.render_html(s)
    strip: str = page.split('id="releases"')[1].split("</section>")[0]
    assert '<span class="rel">0.2.10</span>' in strip, strip
    assert "2026-03-02" in strip and 'href="/#/D-3"' in strip, strip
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
        s: dict[str, Any] = story.build(con)
    h: list[dict[str, Any]] = stage_of(s, "S-1")["decided"]
    assert [x["id"] for x in h] == ["D-4", "D-3", "D-2", "D-5", "D-1"], h
    assert [x["pin"] for x in h] == [True, True, False, False, False], h
    text: str = story.render_text(s)
    decided: str = [ln for ln in text.splitlines() if "decided:" in ln][0]
    assert "D-4 lead: pinned later [pin]" in decided, decided
    assert "D-3 lead: pinned at add [pin]" in text, text
    assert "D-2 lead: cited one [2 cites]" in text, text
    assert "pin taken back [" not in text, "unpinned is not marked"
    page: str = story.render_html(s)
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
        rk_py: Path = Path(__file__).with_name("rk.py")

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
        rkindex: ModuleType = load("rk_index", "rkindex.py")
        con: Any = rkindex.open_index(repo)
        try:
            s: dict[str, Any] = story.build(con)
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
    text: str = story.render_text(s)
    page: str = story.render_html(s)
    assert f"  spec: {spec} (D-3)" in text, text
    assert "goal:" not in text and "first decision" not in text, text
    assert "Stage after" not in text and "Stage after" not in page
    assert f"spec: {spec} (" in page and "goal:" not in page, "spec only, in page"
    assert "first decision" not in page
    assert stage_of(s, "S-1")["spec"] == {"id": "D-3", "title": spec}
    none: str = story.render_text(make(stage_lines("Stage after S-6.", no_spec)))
    assert "goal:" not in none and "spec:" not in none, none
    both: str = story.render_text(make(stage_lines(good, decisions)))
    assert f"  goal: {good}\n  spec: {spec} (D-3)" in both, both


def test_goal_in_every_form_of_a_block() -> None:
    """The goal opens the full block, the two-line form and the folded stage's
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
    text: str = story.render_text(s)
    for n in (1, 2, 3):
        assert f"  goal: Stage number {n} exists to do the thing {n}." in text, text
    page: str = story.render_html(s)
    summary: str = page.split('id="stage-S-1"')[1].split("</summary>")[0]
    assert "Stage number 1 exists to do the thing 1." in summary, summary
    assert stage_of(s, "S-1")["goal"] == "Stage number 1 exists to do the thing 1."


def test_key_decisions_whole_title_and_owner() -> None:
    """The full block prints up to three decisions with their whole title (a title
    is at most 160 characters), pinned first, then the most cited, each with its
    owner; the two-line form keeps one, cut at a word end at 110 or more."""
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
    text: str = story.render_text(s)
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
    # a closed stage that is only the second newest gets the two-line form
    lines2: list[str] = []
    for n in (1, 2):
        lines2 += [
            add(f"2026-0{n}-01T09:00", f"S-{n}", "stage", f"0{n}-software-s{n}",
                "open", "", desc="A long enough description here."),
            add(f"2026-0{n}-01T09:10", f"D-{n}", "decision", f"{n} {title}", "done",
                f"S-{n}", owner="user"),
            ev(f"2026-0{n}-02T09:00", "set", f"S-{n}", status="done"),
        ]
    short: list[str] = [
        ln for ln in story.render_text(make(lines2)).splitlines()
        if ln.startswith("  decided: D-1")]
    assert len(short) == 1, short
    cut: str = short[0].split("user: ", 1)[1]
    assert cut.endswith("..."), cut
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
    text: str = story.render_text(s)
    assert "files: small.py +15 -3" in text, text
    for nope in ("big_new.py", "huge_edit.py", "only_add.py"):
        assert nope not in text and nope not in story.render_html(s), nope
    none: list[str] = [ln.replace("small.py", "x.py").replace('"add": 15', '"add": 0')
                       for ln in lines]
    s2: dict[str, Any] = make(none)
    assert "files:" not in story.render_text(s2), story.render_text(s2)
    assert "<dt>files</dt>" not in story.render_html(s2)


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
        tr: dict[str, Any] = story.trace(con, "src/x.py")
        text: str = story.render_trace(tr)
    assert [n["id"] for n in tr["nodes"] if n["depth"] == 1] == [
        "T-4", "T-3", "T-2", "T-1"], tr["nodes"]  # the data keeps every entry
    changed: list[str] = [ln for ln in text.splitlines() if "CHANGED BY" in ln]
    assert len(changed) == 2, text
    assert changed[0].startswith("  CHANGED BY  T-4 ") and "+7 -1" in changed[0]
    assert changed[1].count("+15 -3") == 1, changed[1]
    assert "same commit c0ffee1: T-2, T-1" in changed[1], changed[1]
    assert text.count("RULED BY: D-1 ") == 1, text  # the ruling once, not per task


def test_no_stage_wording_and_saved_page_note() -> None:
    s: dict[str, Any] = make()
    text: str = story.render_text(s)
    assert "no stage: 1 entries" in text and "unstaged" not in text, text
    served: str = story.render_html(s)
    saved: str = story.render_html(s, app_links=False)
    assert "No stage: 1 entries" in served and "unstaged" not in served.lower()
    note: str = "open it through <code>rk ui</code> and /story to get clickable ids"
    assert note in saved and note not in served, "only the saved file says it"
    assert saved.index("<h1>") < saved.index(note) < saved.index('id="releases"')


def test_html_trace_links() -> None:
    """A served page links each listed entry to its lineage (/api/trace); a saved
    file has no server to ask."""
    with fixture() as (_repo, con):
        s: dict[str, Any] = story.build(con)
    page: str = story.render_html(s)
    assert 'href="/trace?id=T-4"' in page, "a running task in the now block"
    assert 'href="/trace?id=D-1"' in page, "a decision of a closed stage"
    assert 'class="tr"' in page and "/api/trace" not in page, "DB-137: no raw JSON"
    assert "/trace?" not in story.render_html(s, app_links=False)


def test_html_strip_labels_are_not_cut() -> None:
    """DB-137: a stage bar shorter than its label keeps the whole label: every
    bar has a minimum width that fits it and never starts so late that it runs
    past the strip's right end."""
    with fixture() as (_repo, con):
        s: dict[str, Any] = story.build(con)
    page: str = story.render_html(s)
    strip: str = page.split('class="strip"')[1].split('<div class="axis">')[0]
    bars: list[str] = re.findall(r'<a class="(?:open|done)"[^>]*>', strip)
    assert bars and all('style="left:min(' in b for b in bars), bars
    assert "min-width:3.4em" in story.CSS.split(".row a{")[1].split("}")[0]


def test_render_trace_html() -> None:
    """DB-137: the readable trace page: the text of `rk trace`, escaped, with its
    ids linking into the viewer."""
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = story.trace(con, "T-1")
    page: str = story.render_trace_html(tr)
    assert page.startswith("<!doctype html>") and "<pre>" in page, page[:80]
    assert 'href="/#/D-2"' in page and "RULED BY" in page, page
    assert "<script" not in page and "http://" not in page
    tr["nodes"][0]["title"] = "x <b>bold</b>"
    assert "x &lt;b&gt;bold&lt;/b&gt;" in story.render_trace_html(tr)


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
        tr: dict[str, Any] = story.trace(con, "T-1")
    json.dumps(tr)
    assert (tr["root"], tr["kind"]) == ("T-1", "entry"), tr["root"]
    assert ids(tr, "up") == ["D-2", "D-1"], tr["nodes"]  # D-2, then behind it
    d2, d1 = node_of(tr, "D-2"), node_of(tr, "D-1")
    assert (d2["depth"], d2["label"], d2["parent"]) == (1, "RULED BY", "T-1"), d2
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
        one: dict[str, Any] = story.trace(con, "T-1", depth=1)
        up: dict[str, Any] = story.trace(con, "T-1", side="up")
        down: dict[str, Any] = story.trace(con, "T-1", side="down")
    assert sorted(ids(one)) == ["D-2", "DB-1", "T-2"], one["nodes"]
    assert ids(up) == ["D-2", "D-1"], up["nodes"]
    assert sorted(ids(down)) == ["D-4", "DB-1", "T-2"], down["nodes"]


def test_trace_superseded_root_points_to_the_end() -> None:
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = story.trace(con, "D-2")
        end: dict[str, Any] = story.trace(con, "D-3")
    h: dict[str, Any] = tr["head"]
    assert h["chain"] == ["D-2", "D-3"], h
    assert (h["superseded_by"], h["in_force"]) == ("D-3", "D-3"), h
    first: list[str] = story.render_trace(tr).splitlines()[:3]
    assert first[0] == (
        "D-2 decision superseded (user) in S-1 (open), created 2026-01-05"), first
    assert first[1] == "  SUPERSEDED by D-3; in force now: D-3", first
    assert first[2] == "  chain: D-2 -> D-3", first
    assert ids(tr, "up") == ["D-1", "DF-1"], tr["nodes"]
    assert "T-1" in ids(tr, "down"), tr["nodes"]
    # the entry that replaced another: the chain names both, no branch for it
    assert end["head"]["chain"] == ["D-2", "D-3"] and "D-2" not in ids(end), end


def test_trace_text_shape() -> None:
    with fixture(trace_lines()) as (_repo, con):
        text: str = story.render_trace(story.trace(con, "T-1"))
    assert text.splitlines() == [
        "T-1 task done (lead) in S-1 (open), created 2026-01-05",
        "  write the store",
        "UP: why it exists",
        "  RULED BY",
        "    D-2 decision superseded (user) keep one writer",
        "      RULED BY: D-1 decision done (user) use plain files",
        "DOWN: what came of it",
        "  THEN",
        "    T-2 task running (lead) fix the store [1 commit, 1 file]",
        "      DECIDED AFTER: D-4 decision done (user) later ruling [pin]",
        "  RAISED",
        "    DB-1 debt open (lead) no locking",
        "open ends: T-2, DB-1",
    ], text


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
        tr: dict[str, Any] = story.trace(con, "T-3")
        hub: dict[str, Any] = story.trace(con, "D-1")
    assert ids(tr) == ["D-1"], tr["nodes"]  # up one step, then no further
    assert tr["cut"] == [{"id": "D-1", "why": "hub: 15 links"}], tr["cut"]
    assert "not expanded: D-1 (hub: 15 links)" in story.render_trace(tr)
    assert len(hub["nodes"]) == 15, len(hub["nodes"])  # the root is always walked
    chain: list[str] = [add("2026-01-05T09:00", "S-1", "stage", "01-software-x",
                            "open", "")]
    for k in range(1, 41):
        chain.append(add(f"2026-01-05T10:{k:02d}", f"T-{k}", "task", f"step {k}",
                         "open", "S-1", links=[f"T-{k - 1}"] if k > 1 else []))
    with fixture(chain) as (_repo, con):
        big: dict[str, Any] = story.trace(con, "T-1", depth=40)
    assert len(big["nodes"]) == 30 and big["cut"], (len(big["nodes"]), big["cut"])
    assert big["cut"][0]["why"] == "node cap", big["cut"]
    text: str = story.render_trace(big)
    assert len(text.splitlines()) <= 40, len(text.splitlines())
    assert "not expanded: T-32 (node cap)" in text, text
    open_ends: str = [ln for ln in text.splitlines() if ln.startswith("open ends")][0]
    assert open_ends.endswith(" +22"), open_ends  # 8 ids, then the count


def test_trace_line_cap() -> None:
    """The text ends in the command that shows the rest, the foot stays."""
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = story.trace(con, "T-1")
    old: int = story.TRACE_LINES
    story.TRACE_LINES = 8
    try:
        lines: list[str] = story.render_trace(tr).splitlines()
    finally:
        story.TRACE_LINES = old
    assert len(lines) == 8, lines
    assert lines[-2] == "... 6 more lines: rk trace T-1 --json", lines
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
        tr: dict[str, Any] = story.trace(con, "D-1", side="down")
    assert ids(tr) == ["T-1", "DB-2", "DB-3", "DB-4"], tr["nodes"]  # 3 per parent
    assert node_of(tr, "T-1")["more"] == 3, node_of(tr, "T-1")
    assert "      + 3 more" in story.render_trace(tr), story.render_trace(tr)


def test_trace_path() -> None:
    with fixture(trace_lines()) as (_repo, con):
        tr: dict[str, Any] = story.trace(con, "src/store.py")
        text: str = story.render_trace(tr)
        same: dict[str, Any] = story.trace(con, "./src/store.py")
        none: dict[str, Any] = story.trace(con, "src/nothing.py")
    assert (tr["root"], tr["kind"]) == ("src/store.py", "path"), tr["root"]
    assert [n["id"] for n in tr["nodes"] if n["depth"] == 1] == ["T-2", "T-1"], tr
    t1: dict[str, Any] = node_of(tr, "T-1")
    assert (t1["add"], t1["del"], t1["commit"]) == (50, 0, "abc1234"), t1
    d2: dict[str, Any] = node_of(tr, "D-2")
    assert (d2["parent"], d2["label"]) == ("T-1", "RULED BY"), tr["nodes"]
    assert [n["id"] for n in same["nodes"]] == [n["id"] for n in tr["nodes"]]
    assert none["nodes"] == [], none
    lines: list[str] = text.splitlines()
    assert lines[0] == (
        "src/store.py  named by 2 entries (file trail: 2 traced, 0 by reference "
        "only)"), lines[0]
    assert lines[1].startswith("  CHANGED BY  T-2 task running (lead) fix the store")
    assert " +5 -2 " in lines[1] and " +50 -0 " in lines[2], lines[:4]
    assert "      RULED BY: D-2 decision" in text, text
    assert "no entry names this path" in story.render_trace(none)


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
        old: dict[str, Any] = story.trace(con, "src/store.py")
        new: dict[str, Any] = story.trace(con, "src/new.py")
        task: dict[str, Any] = story.trace(con, "T-1", side="up", depth=1)
    d2: dict[str, Any] = node_of(old, "D-2")
    assert (d2["parent"], d2["label"], d2["type"]) == ("T-1", "EARLIER", "event"), d2
    assert d2["label"] == node_of(task, "D-2")["label"], task["nodes"]
    assert "      EARLIER: D-2 event " in story.render_trace(old), old["nodes"]
    # beside a decision, which keeps its label; no task, and nothing logged later
    assert [(n["id"], n["label"]) for n in new["nodes"]] == [
        ("T-3", "CHANGED BY"), ("D-5", "RULED BY"), ("E-1", "EARLIER")], new["nodes"]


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
