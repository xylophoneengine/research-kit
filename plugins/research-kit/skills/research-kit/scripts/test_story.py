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
    """`file` next to this one: -I drops the script dir from sys.path."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(file)
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


story: ModuleType = load("rk_story", "story.py")
os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # hermetic: no claims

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
    assert s1["goal"] == "Build the core.", s1
    assert s1["reason"] == "all shipped", s1
    assert s1["active_days"] == 5, s1  # 01-05 .. 01-08 and 01-20
    s4: dict[str, Any] = stage_of(s, "S-4")
    assert (s4["status"], s4["from"], s4["to"], s4["entries"]) == (
        "planned", "", "", 0), s4
    u: dict[str, Any] = s["unstaged"]
    assert (u["entries"], u["by_type"]) == (1, {"DF": 1}), u
    assert [x["id"] for x in u["items"]] == ["DF-1"], u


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
    assert s1["files"] == [{"path": "src/a.py", "add": 120, "del": 0}], s1["files"]
    assert s1["files_more"] == 0 and s1["files_coverage"] == [1, 1], s1
    s2: dict[str, Any] = stage_of(s, "S-2")
    assert s2["replaced"] == [{"old": "D-1", "new": "D-3"}], s2["replaced"]
    assert s2["replaced_total"] == 1, s2
    assert [f["path"] for f in s2["files"]] == ["src/b.py", "src/a.py"], s2["files"]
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
    assert "unstaged: 1 entries" in text, text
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
    assert "src/a.py" in joined, joined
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
        {"name": "0.2.10", "date": "2026-03-05", "id": "S-3", "stage": "S-3"},
        {"name": "0.2.9", "date": "2026-02-10", "id": "D-3", "stage": "S-2"},
    ], s["releases"]
    assert s["since_release"] == {"name": "0.2.10", "done": 1, "decisions": 2}, s
    assert stage_of(s, "S-3")["releases"] == ["0.2.10"]
    assert stage_of(s, "S-2")["releases"] == ["0.2.9"]
    assert stage_of(s, "S-1")["releases"] == []
    lines: list[str] = story.render_text(s).splitlines()
    assert lines[0].startswith("story: "), lines[0]  # the line right under it:
    assert lines[1] == (
        "releases: 0.2.10 2026-03-05 (S-3) | 0.2.9 2026-02-10 (D-3); "
        "since 0.2.10: 1 done, 2 decisions"
    ), lines[:3]
    full: str = story.render_text(s, full=True)
    block: str = full.split("S-2 ")[1].split("\nS-")[0]
    assert "  released: 0.2.9" in block, block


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
    assert "2026-03-05" in strip and 'href="/#/D-3"' in strip, strip
    assert 'href="#stage-S-2"' in strip, strip  # the stage it belongs to
    assert strip.index("0.2.10") < strip.index("0.2.9"), "newest first"
    assert "Since 0.2.10: 1 task done, 2 decisions" in strip, strip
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

        rk("add", "stage", "software-a", "--open", "--desc", "d")
        rk("add", "decision", "keep it small", "--owner", "user", "--desc", "d",
           "--pin")
        rk("add", "decision", "something else", "--owner", "user", "--desc", "d")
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


def test_main_accepts_the_command_name() -> None:
    """rk.py hands over argv with the command first: `story --format json`."""
    with fixture() as (repo, _con):
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert story.main(["story", "--repo", str(repo), "--format", "json"]) == 0
            assert story.main(["story", "--repo", str(repo), "--all"]) == 0
    assert json.loads(out.getvalue().splitlines()[0])["releases"] == []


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
