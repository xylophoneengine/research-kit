#!/usr/bin/env python3
"""Tests for search/index.py: the derived SQLite index of pm/ledger.jsonl (schema,
rebuild, sync, ranked search on both backends, file and related lookups, the
per-session shown table). Every test points RK_INDEX_DIR at a temp dir.
Run: python3 -I test_rkindex.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import importlib.util
import io
import json
import math
import os
import random
import re
import shutil
import sqlite3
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

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_stand_in as stand  # noqa: E402

SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
os.environ.pop(SID_ENV, None)  # hermetic: no sid on lines the kit stamps itself
os.environ.pop("RK_SESSION_ID", None)  # read first by the core (arch1-r6 I6)
os.environ.pop("CODEX_THREAD_ID", None)  # a Codex shell sets it; read by the core
os.environ.pop("OPENCODE_SESSION_ID", None)  # an opencode shell sets it; same
os.environ.pop("VIBE_SESSION", None)  # a Vibe shell sets it; rk looks the id up
os.environ.pop("RK_VIBE_PID", None)
# safety net: a test that forgets its own RK_INDEX_DIR still stays out of the home
_NET: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
if sys.argv[1:2] != ["--worker"]:  # a worker shares its parent test's index dir
    os.environ["RK_INDEX_DIR"] = str(Path(_NET.name) / "net")
    os.environ["XDG_CACHE_HOME"] = str(Path(_NET.name) / "cache")  # as test_ledger
    os.environ.pop("RK_INDEX_FTS", None)


def _load(name: str, file: str) -> ModuleType:
    """`file` of rk's scripts, loaded by path."""
    if name in sys.modules:
        return sys.modules[name]
    spec: ModuleSpec | None = importlib.util.spec_from_file_location(
        name, stand.SCRIPTS / file
    )
    assert spec is not None and spec.loader is not None
    mod: ModuleType = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look the module up here
    spec.loader.exec_module(mod)
    return mod


_load("rk", "rk.py")  # it makes the package research_kit known
model: ModuleType = importlib.import_module("research_kit.scripts.ledger.core.model")
ledger_store: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.store"
)
ledger_book: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.book"
)
ledger_cli: ModuleType = importlib.import_module("research_kit.scripts.ledger.cli")
rkindex: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.index"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.commands"
)
search_query: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.query"
)

S1: str = "sess-one"
S2: str = "sess-two"


@contextlib.contextmanager
def repo_dir() -> Iterator[Path]:
    """A temp repo with an empty ledger; RK_INDEX_DIR points beside it."""
    old: dict[str, str | None] = {
        k: os.environ.get(k) for k in ("RK_INDEX_DIR", "RK_INDEX_FTS")
    }
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d).resolve() / "repo"
        (repo / "pm" / "kinds").mkdir(parents=True)
        (repo / "pm" / "ledger.jsonl").write_text("")
        os.environ["RK_INDEX_DIR"] = str(Path(d).resolve() / "idx")
        try:
            yield repo
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


def ev(
    n: int, kind: str, eid: str, f: dict[str, object], who: str = "lead",
    sid: str = S1,
) -> dict[str, object]:
    """One ledger event with a fixed time (minute `n`), so dumps are stable."""
    out: dict[str, object] = {
        "ts": f"2026-01-{1 + n // 60:02d}T10:{n % 60:02d}:00+00:00",
        "who": who, "ev": kind, "id": eid, "f": f, "kit": "0.2.10",
    }
    if sid:
        out["sid"] = sid
    return out


def add(
    n: int, eid: str, typ: str, title: str, status: str, owner: str = "lead",
    stage: str = "S-1", sid: str = S1, **more: object,
) -> dict[str, object]:
    f: dict[str, object] = {
        "type": typ, "title": title, "status": status, "owner": owner,
        "stage": stage, "note": "", "links": [], "refs": [],
    }
    f.update(more)
    return ev(n, "add", eid, f, sid=sid)


def frow(path: str, old: str = "", status: str = "M") -> dict[str, object]:
    return {
        "path": path, "old": old, "status": status, "add": 3, "del": 1,
        "commit": "abc1234",
    }


def fixture_events() -> list[dict[str, object]]:
    """A small project: one stage, six decisions (one pinned, one replaced),
    two tasks with traced files, one debt; two sessions."""
    return [
        add(0, "S-1", "stage", "01-software-alpha", "open", stage=""),
        ev(1, "claim", "S-1", {"session": S1}),
        add(2, "D-1", "decision", "use tabs for indentation in generated files",
            "done", owner="user", desc="Generated files are indented with tabs."),
        add(3, "D-2", "decision", "ledger storage is split per stage", "done",
            owner="user", desc="Each stage keeps its own file."),
        add(4, "T-1", "task", "build the splitter", "open", owner="jr1",
            note="DELIVERABLE: the splitter module", links=["D-2"],
            refs=["docs/spec.md:12", "https://example.org/x", "doi:10.1/x"],
            legacy_id="01/W1"),
        ev(5, "set", "T-1", {"status": "running"}, who="hook"),
        ev(6, "set", "T-1", {
            "status": "done", "branch": "t/T-1", "commits": ["abc1234"],
            "files": [frow("src/a.py"), frow("src/new.py", "src/old.py", "R")],
        }),
        add(7, "D-3", "decision", "storage format is one big file", "done",
            refs=["src/a.py"], sid=S2),
        add(8, "D-4", "decision", "storage format is one file per stage", "done",
            owner="user", links=["D-3"], refs=["src/a.py#L3"], supersedes="D-3",
            desc="The ledger is cut into files.", sid=S2),
        ev(9, "set", "D-3", {"status": "superseded", "superseded_by": "D-4"},
           sid=S2),
        add(10, "DB-1", "debt", "splitter drops the last line", "open",
            links=["T-1"], sid=S2),
        ev(11, "set", "D-2", {"pin": True}, sid=S2),
        add(12, "T-2", "task", "document the splitter", "open", owner="jr2",
            note="DELIVERABLE: a page", links=["D-1"], sid=S2),
        ev(13, "set", "T-2", {"status": "done", "files": [frow("src/a.py")]},
           sid=S2),
        add(14, "D-5", "decision", "colour scheme of the viewer is blue", "done",
            owner="user", stage="", sid="", milestone="0.1.0"),
    ]


def put(repo: Path, events: list[dict[str, object]]) -> None:
    """Append through the kit's own writer (it folds and validates them)."""
    ledger_store.append(repo, lambda state: events)


def fixture(repo: Path) -> None:
    put(repo, fixture_events())


DERIVED: tuple[str, ...] = ("entries", "events", "links", "files")


def dump(con: sqlite3.Connection) -> dict[str, list[tuple[object, ...]]]:
    """Every derived table as sorted rows; meta without the build time and
    the ledger's mtime (the tests rewrite the file)."""
    out: dict[str, list[tuple[object, ...]]] = {
        t: sorted(tuple(r) for r in con.execute(f"SELECT * FROM {t}"))
        for t in DERIVED
    }
    out["meta"] = sorted(
        tuple(r)
        for r in con.execute(
            "SELECT * FROM meta WHERE key NOT IN ('built', 'mtime')"
        )
    )
    if rkindex.backend(con) == "fts5":  # it keeps the words and not the texts
        con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS temp.words "
            "USING fts5vocab(main, fts, instance)"
        )
        out["fts"] = sorted(tuple(r) for r in con.execute("SELECT * FROM temp.words"))
    return out


def fresh_dump(repo: Path) -> dict[str, list[tuple[object, ...]]]:
    """The dump of a from-scratch rebuild in its own index dir."""
    keep: str = os.environ["RK_INDEX_DIR"]
    with tempfile.TemporaryDirectory() as d:
        os.environ["RK_INDEX_DIR"] = d
        try:
            con: sqlite3.Connection = rkindex.open_index(repo)
            try:
                return dump(con)
            finally:
                con.close()
        finally:
            os.environ["RK_INDEX_DIR"] = keep


def db_file(con: sqlite3.Connection) -> str:
    """The file behind `con` ('' for an in-memory index)."""
    return str(con.execute("PRAGMA database_list").fetchone()[2])


def ids(hits: list[Any]) -> list[str]:
    return [h.id for h in hits]


# ---- item 1: location, schema, rebuild, open ---------------------------------


def test_index_dir_rule() -> None:
    with repo_dir() as repo:
        base: Path = Path(os.environ["RK_INDEX_DIR"])
        key: str = hashlib.sha256(
            str((repo / "pm" / "ledger.jsonl").resolve()).encode("utf-8")
        ).hexdigest()[:16]
        assert rkindex.index_dir(repo) == base / key, rkindex.index_dir(repo)
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert Path(db_file(con)).resolve() == (base / key / "ledger-2.sqlite")
            assert con.execute("PRAGMA user_version").fetchone()[0] == 16
            # 3: denied wordings are no link (crit1 N1); 4: a denial anywhere in
            # the clause, narrower "no longer" and "was D-n" (DB-138); 5: "instead
            # of", e.g., questions, conditions, quotes (DB-139..DB-143); 6: one
            # field at a time, "May" the month (DB-145, DB-146); 7: "May" only by
            # a date, a quote ends at its clause, passive "by" (DB-154, 144, 147);
            # 8: a quote ends on its line again, passive "by" over a line end;
            # 9: only a stand-alone day number before "May" is a date (DB-156);
            # 10: an event that sets pin to false has the key `unpin` (DB-162)
            # 11: vectors table, kept like shown
            # 12: because and rejected of a decision are searched
            # 13: the line numbers go by the times of the lines (D-655)
            # 14: a # in a folder name stays in the path of a ref
            # 15: the fixed id of an entry, two more kinds of links
            assert rkindex.SCHEMA == 16
            if os.name == "posix":
                assert (base / key).stat().st_mode & 0o777 == 0o700
        finally:
            con.close()
        assert not list(repo.rglob("*.sqlite*")), "nothing new inside the repo"
        assert not (repo / "pm" / ".index").exists(), "RK_INDEX_DIR wins"


SIDE_FILES: frozenset[str] = frozenset({
    ".gitignore", "ledger-2.sqlite", "ledger-2.sqlite-wal", "ledger-2.sqlite-shm",
    "ledger-2.sqlite-journal",
})


def test_default_index_is_in_the_project() -> None:  # D-245
    """Without RK_INDEX_DIR the index is <ledger folder>/.index/ledger-2.sqlite, no
    key folder; the folder ignores itself for git (a `.gitignore` holding `*`,
    written once); SQLite's side files stay in it; nothing else in pm/ changes."""
    with repo_dir() as repo:
        base: Path = Path(os.environ.pop("RK_INDEX_DIR"))
        fixture(repo)
        before: set[str] = {p.name for p in (repo / "pm").iterdir()}
        home: Path = repo / "pm" / ".index"
        assert rkindex.index_dir(repo) == home, rkindex.index_dir(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert Path(db_file(con)).resolve() == home / "ledger-2.sqlite"
            assert not rkindex.is_memory(con)
            rkindex.mark_shown(con, S1, ["e:D-1"])  # a write: side files appear
            names: set[str] = {p.name for p in home.iterdir()}
            assert {".gitignore", "ledger-2.sqlite"} <= names <= SIDE_FILES, names
        finally:
            con.close()
        assert (home / ".gitignore").read_text(encoding="utf-8") == "*\n"
        if os.name == "posix":
            assert home.stat().st_mode & 0o777 == 0o700
        after: set[str] = {p.name for p in (repo / "pm").iterdir()}
        assert after == before | {".index"}, after
        assert not base.exists(), "nothing at the place RK_INDEX_DIR named before"
        # a .gitignore that is there is left as it is
        (home / ".gitignore").write_text("# mine\n*\n", encoding="utf-8")
        rkindex.open_index(repo).close()
        assert (home / ".gitignore").read_text(encoding="utf-8") == "# mine\n*\n"
        # RK_INDEX_DIR, once set, wins again: <base>/<key>, as before
        os.environ["RK_INDEX_DIR"] = str(base)
        key: str = hashlib.sha256(
            str((repo / "pm" / "ledger.jsonl").resolve()).encode("utf-8")
        ).hexdigest()[:16]
        assert rkindex.index_dir(repo) == base / key
        rkindex.open_index(repo).close()
        assert (base / key / "ledger-2.sqlite").is_file()
        assert not (base / key / ".gitignore").exists()


def test_default_index_is_invisible_to_git() -> None:  # D-245
    """A repo that tracks pm/: after a sync `git status` names nothing of
    pm/.index (it ignores itself; no tracked file was touched for it)."""
    if shutil.which("git") is None:
        print("  (skipped: no git here)")
        return
    with repo_dir() as repo:
        os.environ.pop("RK_INDEX_DIR")
        fixture(repo)
        git: list[str] = ["git", "-C", str(repo)]
        clean: dict[str, str] = {
            k: v for k, v in os.environ.items() if not k.startswith("GIT_")
        }
        subprocess.run([*git, "init", "-q"], check=True, env=clean)
        subprocess.run([*git, "add", "pm/ledger.jsonl"], check=True, env=clean)

        def status() -> str:
            return subprocess.run(
                [*git, "status", "--short", "--untracked-files=all"], check=True,
                env=clean, capture_output=True, text=True,
            ).stdout

        before: str = status()
        assert "A  pm/ledger.jsonl" in before.splitlines(), before
        rkindex.open_index(repo).close()
        assert (repo / "pm" / ".index" / "ledger-2.sqlite").is_file()
        assert status() == before, status()
        assert not (repo / ".gitignore").exists(), "no tracked ignore file written"


def test_default_index_follows_the_ledger_of_a_worktree() -> None:  # D-245
    """In a linked worktree the ledger is the main checkout's, and so is the
    index: nothing is made under the worktree."""
    with repo_dir() as repo:
        os.environ.pop("RK_INDEX_DIR")
        fixture(repo)
        tree: Path = repo.parent / "tree"
        tree.mkdir()
        gitdir: Path = repo / ".git" / "worktrees" / "tree"
        gitdir.mkdir(parents=True)
        (tree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
        found: Path = model.find_repo(tree)
        assert found == repo, found
        assert rkindex.index_dir(found) == repo / "pm" / ".index"
        rkindex.open_index(found).close()
        assert (repo / "pm" / ".index" / "ledger-2.sqlite").is_file()
        assert [p.name for p in tree.iterdir()] == [".git"]


def test_default_index_dir_unusable_uses_memory() -> None:  # D-245
    """pm/.index cannot be made (here: a file has that name): the in-memory
    index answers, as for any unusable index dir; nothing is written elsewhere."""
    with repo_dir() as repo:
        base: Path = Path(os.environ.pop("RK_INDEX_DIR"))
        fixture(repo)
        (repo / "pm" / ".index").write_text("not a folder", encoding="utf-8")
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert rkindex.is_memory(con)
            assert con.execute("SELECT count(*) FROM entries").fetchone()[0] > 0
        finally:
            con.close()
        assert (repo / "pm" / ".index").read_text(encoding="utf-8") == "not a folder"
        assert not base.exists() and not list(repo.rglob("*.sqlite*"))


def test_rebuild_tables() -> None:
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            rows: list[sqlite3.Row] = con.execute(
                "SELECT * FROM entries ORDER BY rid"
            ).fetchall()
            assert [r["id"] for r in rows] == [
                "S-1", "D-1", "D-2", "T-1", "D-3", "D-4", "DB-1", "T-2", "D-5"
            ], [r["id"] for r in rows]
            by: dict[str, sqlite3.Row] = {r["id"]: r for r in rows}
            t1: sqlite3.Row = by["T-1"]
            assert (t1["type"], t1["status"], t1["owner"], t1["stage"]) == (
                "task", "done", "jr1", "S-1"
            )
            assert t1["label"] == "01/W1" and by["D-1"]["label"] == ""
            assert (t1["first_line"], t1["last_line"]) == (5, 7), tuple(t1)
            assert (t1["prefix"], t1["num"]) == ("T", 1)
            assert t1["uid"] == model.line_key(fixture_events()[4])
            assert t1["born"] == model.time_of({"ts": t1["created"]})
            assert t1["created"].startswith("2026-01-01T10:04")
            assert t1["updated"].startswith("2026-01-01T10:06")
            assert [r["id"] for r in rows if r["pin"]] == ["D-2"]
            assert {r["id"]: r["milestone"] for r in rows if r["milestone"]} == {
                "D-5": "0.1.0"
            }
            assert by["D-1"]["milestone"] == ""
            assert {r["id"]: r["cited"] for r in rows if r["cited"]} == {
                "D-1": 1, "D-2": 1, "D-3": 1, "T-1": 1  # D-4 cites D-3 once
            }
            assert sorted(r["id"] for r in rows if r["inforce"]) == [
                "D-1", "D-2", "D-4", "D-5"
            ]
            # the stored json is the fold state: it rebuilds the kit's Entry
            state: dict[str, object] = ledger_store.load(repo)
            for r in rows:
                assert model.Entry(**json.loads(r["json"])) == state[r["id"]], r["id"]
            assert rkindex.entry(con, "D-2") == json.loads(by["D-2"]["json"])
            assert rkindex.entry(con, "D-99") is None
            evs: list[sqlite3.Row] = con.execute(
                "SELECT * FROM events ORDER BY line"
            ).fetchall()
            assert [r["line"] for r in evs] == list(range(1, 16))
            assert tuple(evs[1]) == (
                2, "2026-01-01T10:01:00+00:00", "lead", "claim", "S-1", S1, "",
                "session",
            ), tuple(evs[1])
            assert (evs[5]["who"], evs[5]["status"], evs[5]["keys"]) == (
                "hook", "running", "status"
            )
            assert evs[6]["keys"] == "branch,commits,files,status"
            assert evs[14]["sid"] == ""
            links: set[tuple[object, ...]] = {
                tuple(r) for r in con.execute("SELECT src, dst, kind FROM links")
            }
            assert links == {
                ("T-1", "D-2", "link"), ("D-4", "D-3", "link"),
                ("D-4", "D-3", "supersedes"), ("DB-1", "T-1", "link"),
                ("T-2", "D-1", "link"), ("D-3", "D-4", "superseded_by"),
            }, links
            files: set[tuple[object, ...]] = {
                tuple(r) for r in con.execute("SELECT id, path, kind FROM files")
            }
            assert files == {
                ("T-1", "src/a.py", "file"), ("T-1", "src/new.py", "file"),
                ("T-1", "src/old.py", "old"), ("T-1", "docs/spec.md", "ref"),
                ("D-3", "src/a.py", "ref"), ("D-4", "src/a.py", "ref"),
                ("T-2", "src/a.py", "file"),
            }, files
            meta: dict[str, str] = {
                r["key"]: r["value"] for r in con.execute("SELECT * FROM meta")
            }
            path: Path = repo / "pm" / "ledger.jsonl"
            assert set(meta) == {
                "ledger_path", "size", "mtime", "lines", "guard", "kit", "built",
                "fts",
            }, set(meta)
            assert meta["ledger_path"] == str(path.resolve())
            assert int(meta["size"]) == path.stat().st_size
            assert meta["lines"] == "15"
            assert meta["guard"] == hashlib.sha256(path.read_bytes()).hexdigest()
            assert meta["fts"] in ("0", "1")
            if meta["fts"] == "1":
                n: int = con.execute("SELECT count(*) FROM fts").fetchone()[0]
                assert n == len(rows)
        finally:
            con.close()


def test_sync_states() -> None:
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo, sync=False)
        try:
            assert rkindex.sync(con, repo) == "rebuild"
            assert rkindex.sync(con, repo) == "fresh"
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            assert rkindex.sync(con, repo) == "tail"
            assert rkindex.entry(con, "D-6") is not None
            assert ids(search_query.search(con, "ruling")) == ["D-6"]
            assert rkindex.sync(con, repo) == "fresh"
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()
        again: sqlite3.Connection = rkindex.open_index(repo)
        try:  # a second open finds the file fresh and reads the same rows
            assert rkindex.sync(again, repo) == "fresh"
            assert dump(again) == fresh_dump(repo)
        finally:
            again.close()


def test_incremental_equals_rebuild() -> None:
    """R4: build on a prefix of the ledger, sync on the whole: same tables as
    a rebuild from scratch, for 20 cut points."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [  # a tail that touches entries it does not name (claims)
            add(20, "S-2", "stage", "02-software-beta", "open", stage=""),
            ev(21, "claim", "S-2", {"session": S1}),  # ends S1's claim on S-1
            ev(22, "claim", "S-1", {"session": S2}),
            add(23, "T-3", "task", "step one of the plan", "open", note="n",
                links=["D-2"], refs=["docs/plan.md"], stage="S-2"),
            ev(24, "set", "T-3", {"status": "running"}, who="hook"),
            ev(25, "set", "D-1", {"pin": True, "note": "the user said so"}),
            add(26, "D-6", "decision", "tabs are four columns wide", "done",
                owner="user", links=["D-1"], supersedes="D-1"),
            ev(27, "set", "D-1", {"status": "superseded", "superseded_by": "D-6"}),
            ev(28, "set", "T-3", {
                "status": "done", "links": ["D-2", "D-6"], "refs": [],
                "files": [frow("src/b.py"), frow("src/a.py")],
            }),
            ev(29, "set", "S-1", {"status": "done"}),  # a close ends S2's claim
            ev(30, "claim", "S-1", {"session": S1}),  # ignored: S-1 is closed
            ev(31, "claim", "S-2", {"session": ""}),  # unclaim
            add(32, "DB-2", "debt", "plan page is out of date", "open", stage="S-2",
                links=["T-3"], sid=""),
        ])
        path: Path = repo / "pm" / "ledger.jsonl"
        whole: bytes = path.read_bytes()
        lines: list[bytes] = whole.splitlines(keepends=True)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        cuts: list[int] = list(range(len(lines) - 20, len(lines)))
        assert len(cuts) == 20 and cuts[0] >= 1
        for cut in cuts:
            path.write_bytes(b"".join(lines[:cut]))
            con: sqlite3.Connection = rkindex.open_index(repo)
            try:
                path.write_bytes(whole)
                assert rkindex.sync(con, repo) == "tail", cut
                assert dump(con) == want, cut
                assert rkindex.sync(con, repo) == "fresh", cut
            finally:
                con.close()


def test_tail_equals_rebuild_on_given_ledger() -> None:
    """R4 on a ledger of your own: RK_TEST_LEDGER=<a ledger.jsonl copy>. The
    file is copied into a temp repo; 20 cut points; timings printed. Skipped
    when the variable is unset."""
    given: str = os.environ.get("RK_TEST_LEDGER", "")
    if not given:
        return
    whole: bytes = Path(given).read_bytes()
    lines: list[bytes] = whole.splitlines(keepends=True)
    n: int = len(lines)
    backs: tuple[int, ...] = (
        1, 2, 3, 5, 8, 13, 21, 34, 55, 89, 144, 233, 377, 610, 10, 50, 100,
        n // 4, n // 3, n // 2,
    )
    cuts: list[int] = sorted({max(1, n - b) for b in backs})
    with repo_dir() as repo:
        path: Path = repo / "pm" / "ledger.jsonl"
        path.write_bytes(whole)
        t0: float = time.perf_counter()
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        t_rebuild: float = time.perf_counter() - t0
        t_tail: list[float] = []
        for cut in cuts:
            path.write_bytes(b"".join(lines[:cut]))
            con: sqlite3.Connection = rkindex.open_index(repo)
            try:
                path.write_bytes(whole)
                t0 = time.perf_counter()
                assert rkindex.sync(con, repo) == "tail", cut
                t_tail.append(time.perf_counter() - t0)
                assert dump(con) == want, cut
            finally:
                con.close()
        t0 = time.perf_counter()
        con = rkindex.open_index(repo)
        hits: list[Any] = search_query.search(con, "storage index search decisions")
        t_fresh: float = time.perf_counter() - t0
        con.close()
        print(
            f"  ({n} lines, {len(cuts)} cuts: open+rebuild+dump "
            f"{t_rebuild * 1000:.0f} ms; tail fold of the last line "
            f"{t_tail[-1] * 1000:.1f} ms, of the last half "
            f"{t_tail[0] * 1000:.0f} ms; fresh open+search {t_fresh * 1000:.1f} ms, "
            f"{len(hits)} hits)"
        )


def test_partial_last_line_waits() -> None:
    """A last line an append is still writing is not indexed until it is whole,
    on the tail path and on a rebuild; a whole last line without its newline is."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            before: dict[str, list[tuple[object, ...]]] = dump(con)
            line: str = json.dumps(add(20, "D-6", "decision", "one more", "done"))
            with path.open("a") as fh:
                fh.write(line[:40])
            assert rkindex.sync(con, repo) == "fresh"
            assert dump(con) == before and rkindex.entry(con, "D-6") is None
            assert dump(con) == fresh_dump(repo)  # a rebuild waits the same way
            with path.open("a") as fh:
                fh.write(line[40:])  # whole now, no newline yet
            assert rkindex.sync(con, repo) == "tail"
            assert rkindex.entry(con, "D-6") is not None
            assert dump(con) == fresh_dump(repo)
            assert rkindex.sync(con, repo) == "fresh"
            put(repo, [add(21, "D-7", "decision", "and another", "done")])
            assert rkindex.sync(con, repo) == "tail"
            row: sqlite3.Row = con.execute(
                "SELECT first_line FROM entries WHERE id = 'D-7'"
            ).fetchone()
            assert row[0] == 17, row[0]
            assert dump(con) == fresh_dump(repo)
            with path.open("a") as fh:
                fh.write("\n\n")  # blank lines only: nothing to fold
            assert rkindex.sync(con, repo) in ("tail", "fresh")
            assert dump(con) == fresh_dump(repo)
            assert rkindex.sync(con, repo) == "fresh"
        finally:
            con.close()


def test_midfile_insert_rebuilds() -> None:
    """R5: a line inserted mid-file (union merge) or a shrunk file gives a
    full rebuild and a correct index."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            path: Path = repo / "pm" / "ledger.jsonl"
            lines: list[str] = path.read_text().splitlines()
            extra: str = json.dumps(
                ev(4, "set", "D-2", {"note": "merged in from another branch"})
            )
            path.write_text("\n".join(lines[:5] + [extra] + lines[5:]) + "\n")
            assert rkindex.sync(con, repo) == "rebuild"
            assert dump(con) == fresh_dump(repo)
            got: dict[str, object] | None = rkindex.entry(con, "D-2")
            assert got is not None and got["note"] == "merged in from another branch"
            row: sqlite3.Row = con.execute(
                "SELECT first_line, last_line FROM entries WHERE id = 'T-1'"
            ).fetchone()
            assert tuple(row) == (5, 8), tuple(row)
            path.write_text("\n".join(lines[:4]) + "\n")  # shrunk
            assert rkindex.sync(con, repo) == "rebuild"
            assert dump(con) == fresh_dump(repo)
            assert rkindex.entry(con, "T-1") is None
        finally:
            con.close()


def test_older_line_in_the_tail_rebuilds() -> None:  # D-654, D-655
    """The state follows the times of the lines, not their places, and a line twice
    counts once: a tail with an older line, or with a line that is indexed already,
    gives a rebuild; lines of the same second as the last indexed one do not."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        con: sqlite3.Connection = rkindex.open_index(repo)
        newer: dict[str, object] = ev(30, "set", "D-2", {"note": "newer"})
        same: dict[str, object] = ev(30, "set", "D-1", {"note": "same second"})
        east: dict[str, object] = {  # the same second in another time zone
            **ev(30, "set", "D-3", {"note": "east"}),
            "ts": "2026-01-01T12:30:00+02:00",
        }
        try:
            for how, line, eid, note in (
                ("tail", newer, "D-2", "newer"),
                ("tail", same, "D-1", "same second"),
                ("tail", east, "D-3", "east"),
                ("rebuild", east, "D-3", "east"),  # the last indexed line again
                ("rebuild", newer, "D-2", "newer"),
                ("rebuild", ev(29, "set", "D-2", {"note": "older"}), "D-2", "newer"),
                ("rebuild", {**ev(31, "set", "D-2", {"note": "no time"}), "ts": "x"},
                 "D-2", "no time"),
            ):
                with path.open("a") as fh:
                    fh.write(json.dumps(line) + "\n")
                assert rkindex.sync(con, repo) == how, line
                assert dump(con) == fresh_dump(repo), line
                got: dict[str, object] | None = rkindex.entry(con, eid)
                assert got is not None and got["note"] == note, (line, got)
        finally:
            con.close()


def test_change_above_its_add() -> None:  # DB-377
    """A change that is older than the add of its entry and stands above it counts
    right after the add, in new lines as in an index that is built anew."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        con: sqlite3.Connection = rkindex.open_index(repo)
        early: dict[str, object] = ev(40, "set", "T-90", {"note": "early"})
        try:
            with path.open("a") as fh:
                for x in (early, add(41, "T-90", "task", "its add", "open")):
                    fh.write(json.dumps(x) + "\n")
            rkindex.sync(con, repo)
            got: dict[str, object] | None = rkindex.entry(con, "T-90")
            assert got is not None and got["note"] == "early", got
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


def test_index_goes_by_time() -> None:  # D-655
    """The rows are the same wherever git put the lines of the other computer: `line`,
    `first_line` and `last_line` number them by their times, from the start and in a
    tail."""
    tables: tuple[str, ...] = ("entries", "events", "links", "files", "fts")
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        lines: list[str] = path.read_text().splitlines()
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        for cut in (3, 7, 12):  # the later half of the ledger comes first
            path.write_text("\n".join(lines[:1] + lines[cut:] + lines[1:cut]) + "\n")
            got: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
            assert [got.get(t) for t in tables] == [want.get(t) for t in tables], cut
        path.write_text("\n".join(lines[:12]) + "\n")
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            path.write_text("\n".join([*lines[:12], *reversed(lines[12:])]) + "\n")
            assert rkindex.sync(con, repo) == "tail"
            got = dump(con)
            assert [got.get(t) for t in tables] == [want.get(t) for t in tables]
        finally:
            con.close()


def test_double_number_rebuilds() -> None:  # T-501
    """A number that two computers used: the error it was without rk's flag; with it
    the sync repairs the ledger first. A renumber line in the tail, or a line that
    means the moved entry by its old number, gives a rebuild; other lines do not."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        con: sqlite3.Connection = rkindex.open_index(repo)

        def write(*lines: dict[str, object]) -> None:
            with path.open("a") as fh:
                fh.write("".join(json.dumps(x) + "\n" for x in lines))

        def synced(how: str) -> dict[str, list[tuple[object, ...]]]:
            assert rkindex.sync(con, repo) == how
            assert dump(con) == fresh_dump(repo)
            return dump(con)

        def after(n: int, kind: str, eid: str, **f: object) -> dict[str, object]:
            """A line that is later than the repair, which has the time of today."""
            return {**ev(n, kind, eid, f), "ts": f"2099-01-01T10:{n}:00+00:00"}

        try:
            before: dict[str, list[tuple[object, ...]]] = dump(con)
            other: dict[str, object] = add(20, "T-1", "task", "from B", "open")
            write(other)
            try:
                rkindex.sync(con, repo)
            except model.DuplicateId:
                pass
            else:
                raise AssertionError("a double number without the flag is an error")
            assert dump(con) == before
            ledger_store.REPAIRS.start()
            synced("rebuild")
            said: list[str] = ledger_store.REPAIRS.take()
            assert said == [
                'two entries were T-1: "from B" (added later) is now T-3'
            ], said
            got: dict[str, object] | None = rkindex.entry(con, "T-3")
            assert got is not None and got["title"] == "from B", got
            put(repo, [after(21, "set", "T-3", note="by its number of now")])
            synced("tail")
            late: dict[str, object] = after(22, "set", "T-1", note="written on B")
            write({**late, "on": {"T-1": model.line_key(other)[:8]}})
            synced("rebuild")
            got = rkindex.entry(con, "T-3")
            assert got is not None and got["note"] == "written on B", got
            got = rkindex.entry(con, "T-1")
            assert got is not None and got["title"] == "build the splitter", got
            write(after(23, "renumber", "T-2", to="T-9", lines=[
                model.line_key(json.loads(path.read_text().splitlines()[12]))
            ]))
            synced("rebuild")
            got = rkindex.entry(con, "T-9")
            assert got is not None and got["title"] == "document the splitter", got
        finally:
            ledger_store.REPAIRS.stop()
            ledger_store.REPAIRS.take()
            con.close()


def test_index_of_another_computer() -> None:  # T-541
    """A cloud folder brings the other computer's index file along with, before or after
    its ledger, for a project at the same path: its rows count only for the lines that
    are in this ledger too."""
    def task(n: int, eid: str, title: str) -> dict[str, object]:
        return add(n, eid, "task", title, "open")

    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        base: bytes = path.read_bytes()
        db: Path = rkindex.index_dir(repo) / rkindex.INDEX_FILE
        for theirs, how in (
            ([], "tail"),  # older: all of it stands in this ledger
            ([task(20, "T-9", "written there")], "rebuild"),  # ends at a line end here
            ([task(20 + k, f"T-{9 + k}", f"there {k}") for k in range(9)], "rebuild"),
        ):
            path.write_bytes(base)
            if theirs:
                put(repo, theirs)
            rkindex.open_index(repo).close()
            index: bytes = db.read_bytes()
            path.write_bytes(base)
            put(repo, [task(20, "T-9", "written here!"), task(21, "T-20", "more")])
            rkindex.open_index(repo).close()  # the index of this computer
            db.write_bytes(index)
            con: sqlite3.Connection = rkindex.open_index(repo, sync=False)
            try:
                assert rkindex.sync(con, repo) == how, theirs
                assert dump(con) == fresh_dump(repo), theirs
                got: dict[str, object] | None = rkindex.entry(con, "T-9")
                assert got is not None and got["title"] == "written here!", got
            finally:
                con.close()


def test_same_length_edit_rebuilds() -> None:
    """A hand fix that keeps the file length (crit1 F5): the changed mtime
    makes the next sync a rebuild, not 'fresh'."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert rkindex.sync(con, repo) == "fresh"
            stored: str = con.execute(
                "SELECT value FROM meta WHERE key = 'mtime'"
            ).fetchone()[0]
            assert stored == str(path.stat().st_mtime_ns)
            raw: bytes = path.read_bytes()
            fixed: bytes = raw.replace(b"build the splitter", b"build the splatter")
            assert fixed != raw and len(fixed) == len(raw)
            before: os.stat_result = path.stat()
            path.write_bytes(fixed)
            # two seconds later, also on a file system with coarse time stamps
            later: int = before.st_mtime_ns + 2_000_000_000
            os.utime(path, ns=(later, later))
            assert rkindex.sync(con, repo) == "rebuild"
            got: dict[str, object] | None = rkindex.entry(con, "T-1")
            assert got is not None and got["title"] == "build the splatter"
            assert dump(con) == fresh_dump(repo)
            assert rkindex.sync(con, repo) == "fresh"
            later += 1000  # touched, same bytes (Windows counts in steps of 100 ns)
            os.utime(path, ns=(later, later))
            assert rkindex.sync(con, repo) == "rebuild"
            assert rkindex.sync(con, repo) == "fresh"
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            assert rkindex.sync(con, repo) == "tail"  # a grown file still tails
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


def test_unwritable_dir_uses_memory() -> None:
    """R20: RK_INDEX_DIR that is a file: an in-memory index, same content."""
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        blocker: Path = repo.parent / "not-a-dir"
        blocker.write_text("x")
        os.environ["RK_INDEX_DIR"] = str(blocker)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert db_file(con) == "", db_file(con)
            assert rkindex.is_memory(con)
            assert dump(con) == want
            assert blocker.read_text() == "x"
        finally:
            con.close()


def test_corrupt_index_rebuilds() -> None:
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        folder: Path = rkindex.index_dir(repo)
        folder.mkdir(parents=True)
        (folder / "ledger-2.sqlite").write_bytes(b"this is not a database" * 100)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert dump(con) == want
        finally:
            con.close()


def test_ledger_error_propagates() -> None:
    """A ledger that does not fold raises the kit's own LedgerError."""
    with repo_dir() as repo:
        (repo / "pm" / "ledger.jsonl").write_bytes(b"\x00garbage\n{not json\n")
        try:
            rkindex.open_index(repo)
        except model.LedgerError as e:
            assert "pm/ledger.jsonl:1" in str(e), str(e)
        else:
            raise AssertionError("no LedgerError")


# ---- item 3: terms, ranked search on both backends ---------------------------


@contextlib.contextmanager
def index() -> Iterator[sqlite3.Connection]:
    """The fixture's index, open."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            yield con
        finally:
            con.close()


def test_a_mention_is_cut_out_as_a_whole_word_only() -> None:
    with repo_dir() as repo:
        put(repo, [
            add(1, "D-1", "decision", "the axis font", "done", legacy_id="plot"),
            add(2, "D-2", "decision", "plotting goes through matplotlib", "done"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            got: list[str] = ids(search_query.search(con, "plot and plotting"))
        finally:
            con.close()
    assert sorted(got) == ["D-1", "D-2"], got


def near(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def test_terms() -> None:
    got: list[str] = search_query.terms(
        "The Ledger, the ledger and Storage of 2026 xy!"
    )
    assert got == ["ledger", "storage", "2026"], got
    many: str = " ".join(f"word{k}" for k in range(60))
    assert search_query.terms(many) == [f"word{k}" for k in range(40)]
    assert search_query.terms("") == [] and search_query.terms("a an of to") == []
    # a slash command is text like any other
    assert search_query.terms("/research-kit:rk-sync") == ["research", "kit", "sync"]


def test_find_stems() -> None:
    """R6: the fixture says "ledger storage is split per stage"; the query
    says "splitting the ledgers"."""
    with index() as con:
        hits: list[Any] = search_query.search(con, "splitting the ledgers")
        assert ids(hits) == ["D-2", "D-4"], ids(hits)
        top, second = hits
        assert isinstance(top, search_query.Hit)
        assert (top.type, top.status, top.owner, top.stage) == (
            "decision", "done", "user", "S-1"
        )
        assert top.title == "ledger storage is split per stage"
        assert top.pin is True and top.inforce is True
        # weight: 1 + pin 1.0 + in force 0.25 + cited once 0.1 (owner weighs nothing)
        assert near(top.rel, 1.0) and near(top.score, 2.35), (top.rel, top.score)
        assert top.why == "" and top.head == ("splitting", "ledgers"), top
        assert second.head == ()  # "ledger" is in D-4's desc only
        assert top.terms == ("splitting", "ledgers"), top.terms
        # D-4 has "ledger" in its desc only: 0.6 * idf(ledger) / (idf + idf)
        assert second.terms == ("ledgers",) and second.pin is False
        # 9 entries: "split" is in 1 (idf ln 10), "ledger" in 2 (idf ln 5.5)
        want: float = 0.6 * math.log(5.5) / (math.log(10.0) + math.log(5.5))
        assert near(second.rel, want), (second.rel, want)
        assert near(second.score, second.rel * 1.25), second.score
        assert all(0.0 <= h.rel <= 1.0 for h in hits)


def test_scan_backend_same_top() -> None:
    """R19: RK_INDEX_FTS=0 answers from a scan with the same ranking."""
    queries: tuple[str, ...] = (
        "splitting the ledgers", "storage", "splitter",
        "documents about generated indentation", "nothing matches zebra",
    )
    with index() as con:
        first: str = rkindex.backend(con)
        with_fts: list[list[tuple[str, float]]] = [
            [(h.id, round(h.rel, 6)) for h in search_query.search(con, q)]
            for q in queries
        ]
        os.environ["RK_INDEX_FTS"] = "0"
        assert rkindex.backend(con) == "scan"
        scan: list[list[tuple[str, float]]] = [
            [(h.id, round(h.rel, 6)) for h in search_query.search(con, q)]
            for q in queries
        ]
        assert scan[0][0][0] == "D-2", scan[0]
        assert scan[4] == []
        if first == "fts5":
            assert scan == with_fts, (scan, with_fts)
        else:
            print("  (no FTS5 in this SQLite: scan only)")


def test_search_filters_and_order() -> None:
    with index() as con:
        all3: list[Any] = search_query.search(con, "splitter")
        # T-1 is cited once; equal score: newest update first
        assert ids(all3) == ["T-1", "T-2", "DB-1"], ids(all3)
        assert all(near(h.rel, 1.0) for h in all3)
        assert [round(h.score, 6) for h in all3] == [1.1, 1.0, 1.0]
        assert ids(
            search_query.search(con, "splitter", types=("task",))
        ) == ["T-1", "T-2"]
        assert ids(search_query.search(con, "splitter", types=("debt", "stage"))) == [
            "DB-1"
        ]
        assert ids(search_query.search(con, "splitter", limit=1)) == ["T-1"]
        staged: list[Any] = search_query.search(con, "splitter", ctx_stage="S-1")
        assert [round(h.score, 6) for h in staged] == [1.6, 1.5, 1.5], staged
        assert ids(search_query.search(con, "storage")) == ["D-2", "D-4", "D-3"]
        assert ids(search_query.search(con, "storage", inforce=True)) == ["D-2", "D-4"]
        assert ids(search_query.search(con, "viewer colour")) == ["D-5"]
        assert search_query.search(con, "viewer colour", stage="S-1") == []
        blank: list[Any] = search_query.search(con, "viewer colour", ctx_stage="")
        assert near(blank[0].score, 1.25), blank  # '' is no stage to share
        assert search_query.search(con, "") == [] and search_query.search(
            con, "of the"
        ) == []


def test_gate_inputs() -> None:
    """What the prompt hook's gate reads off a Hit: rel against GATE_REL, the
    matched terms, an exact mention (MENTION prefix), pin and inforce."""
    assert search_query.GATE_REL == 0.34 and search_query.MENTION == "="
    with index() as con:
        one: list[Any] = search_query.search(con, "storage")
        assert all(h.terms == ("storage",) for h in one), one  # 1 term: no pointer
        by_id: list[Any] = search_query.search(con, "what about D-3 and D-99?")
        assert ids(by_id) == ["D-3"] and by_id[0].terms == ("=D-3",), by_id
        assert near(by_id[0].rel, 1.0)
        assert by_id[0].inforce is False and by_id[0].pin is False
        by_label: list[Any] = search_query.search(con, "status of 01/W1, please")
        assert ids(by_label) == ["T-1"] and by_label[0].terms == ("=01/W1",)
        by_path: list[Any] = search_query.search(con, "please fix src/a.py.")
        assert sorted(ids(by_path)) == ["D-3", "D-4", "T-1", "T-2"], ids(by_path)
        assert all(h.terms == ("=src/a.py",) and near(h.rel, 1.0) for h in by_path)
        assert ids(by_path)[0] == "D-4"  # in force outranks the rest
        both: list[Any] = search_query.search(con, "D-4 storage splitting ledgers")
        d4: Any = next(h for h in both if h.id == "D-4")
        assert d4.terms == ("=D-4", "storage", "ledgers"), d4.terms
        assert near(d4.rel, 1.0)
        weak: list[Any] = search_query.search(con, "splitting the ledgers")
        assert weak[1].rel < search_query.GATE_REL <= weak[0].rel
        # a word no entry holds weighs like one that a single entry holds
        half: list[Any] = search_query.search(con, "splitting zebra")
        assert ids(half) == ["D-2"] and near(half[0].rel, 0.5), half


def test_semantic_fusion() -> None:
    """D-318 (arch3 R5, R6): exact mentions first, in lexical order; the rest
    by reciprocal-rank fusion (k=60, equal weights) of the lexical list without
    the stage weight and the candidates with a fresh vector by cosine; ties keep
    lexical, then vector order. score = the fused value (a mention: the top
    one), rel and terms stay lexical. A provider that raises, or has a vector
    for no candidate, leaves today's lexical result, stage weight included."""
    seen: list[tuple[str, list[tuple[str, str]]]] = []
    cos: dict[str, float] = {
        "T-2": 0.9, "D-4": 0.8, "D-5": 0.7, "D-3": 0.1, "X-9": 0.99
    }

    def provider(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        seen.append((query, docs))
        return list(cos.items())  # X-9 is no entry, others may be no candidate

    def broken(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        raise RuntimeError("no model")

    def empty(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        return []

    k: int = search_query.RRF_K
    assert k == 60
    with index() as con:
        # a mention inside a longer question (retest2 R03); idf blue ln 10,
        # format ln 5.5; with the stage weight (ctx S-1): D-1 1.85 (mention),
        # D-4 0.744, D-5 0.718, D-3 0.681; without it: D-1 1.35, D-5 0.718,
        # D-4 0.532, D-3 0.468
        q: str = "what is D-1 about? blue format"
        lexical: list[Any] = search_query.search(con, q, ctx_stage="S-1")
        assert ids(lexical) == ["D-1", "D-4", "D-5", "D-3"], ids(lexical)
        assert ids(search_query.search(con, q)) == ["D-1", "D-5", "D-4", "D-3"]
        hits: list[Any] = search_query.search(
            con, q, ctx_stage="S-1", semantic=provider
        )
        # word list D-1 D-5 D-4 D-3, meaning list T-2 D-4 D-5 D-3: D-5 1/62+1/63
        # ties D-4 1/63+1/62 (word order wins: D-4's stage weight must not lift
        # it), D-3 2/64, D-1 1/61 ties the vector-only T-2; D-1 is mentioned
        assert ids(hits) == ["D-1", "D-5", "D-4", "D-3", "T-2"], ids(hits)
        top: float = 1 / (k + 2) + 1 / (k + 3)
        want: list[float] = [top, top, top, 2 / (k + 4), 1 / (k + 1)]
        assert all(near(h.score, w) for h, w in zip(hits, want)), hits
        assert [(h.word, h.meaning, h.cos) for h in hits] == [
            (1, 0, None), (2, 3, 0.7), (3, 2, 0.8), (4, 4, 0.1), (0, 1, 0.9)
        ], hits
        assert hits[0].terms == ("=D-1",) and near(hits[0].rel, 1.0)
        assert hits[1].terms == ("blue",) and near(hits[1].rel, lexical[2].rel)
        assert hits[4].terms == () and near(hits[4].rel, 0.0)
        assert len(seen) == 1 and seen[0][0] == q
        assert seen[0][1] == rkindex.docs(con)  # every candidate, docs()' text
        docs: dict[str, str] = dict(seen[0][1])
        assert len(docs) == 9 and docs["D-4"] == (
            "storage format is one file per stage The ledger is cut into files."
        ), docs
        only: list[Any] = search_query.search(
            con, q, types=("decision",), inforce=True, semantic=provider
        )
        assert [i for i, _ in seen[1][1]] == ["D-1", "D-2", "D-4", "D-5"]
        # word D-1 D-5 D-4, meaning D-4 D-5: D-4 1/63+1/61 > D-5 2/62
        assert ids(only) == ["D-1", "D-4", "D-5"], ids(only)
        # R6: today's lexical answer, stage weight included
        assert search_query.search(con, q, ctx_stage="S-1", semantic=broken) == lexical
        assert search_query.search(con, q, ctx_stage="S-1", semantic=empty) == lexical
        assert search_query.search(con, q, types=("debt",), semantic=provider) == []


def test_search_skips_events() -> None:  # D-641
    """Events are left out by word, by an exact mention and by meaning, and do not
    change the numbers of the others; events=True and types=("event",) find them."""
    more: list[dict[str, object]] = [
        add(20, "E-1", "event", "storage talk", "done", refs=["src/a.py"]),
        add(21, "E-2", "event", "storage again", "done", pin=True),
        add(22, "D-6", "decision", "storage pause", "done"),
        ev(23, "set", "D-6", {"type": "event"}),
    ]
    found: set[str] = {"E-1", "E-2", "D-6"}

    def provider(query: str, docs: list[tuple[str, str]]) -> list[tuple[str, float]]:
        cos: dict[str, float] = {"E-1": 0.9, "D-6": 0.8, "D-5": 0.7}
        return [(i, cos[i]) for i, _ in docs if i in cos]

    for fts in ("1", "0"):
        with repo_dir() as repo:
            os.environ["RK_INDEX_FTS"] = fts
            fixture(repo)
            con: sqlite3.Connection = rkindex.open_index(repo)
            try:
                before: list[Any] = search_query.search(con, "storage src/a.py")
                put(repo, more)
                rkindex.sync(con, repo)
                assert search_query.search(con, "storage src/a.py") == before, fts
                assert search_query.search(con, "what is E-1?") == []
                near_by: list[Any] = search_query.search(
                    con, "storage", semantic=provider
                )
                assert "D-5" in ids(near_by) and not found & set(ids(near_by)), near_by
                for hits in (
                    search_query.search(con, "storage", types=("event",)),
                    search_query.search(
                        con, "storage", types=("event",), semantic=provider
                    ),
                ):
                    assert set(ids(hits)) == found, hits
                every: list[str] = ids(search_query.search(con, "storage", events=True))
                assert found < set(every) and "D-4" in every, every
                force: list[Any] = search_query.search(con, "storage", inforce=True)
                assert "D-4" in ids(force) and "D-6" not in ids(force), force
            finally:
                con.close()


def test_search_reads_because_and_rejected() -> None:
    """The user's words of a decision are searched; an index of an older rk, which
    does not hold them, is rebuilt when it is opened."""
    said: dict[str, object] = add(
        20, "D-6", "decision", "one more ruling", "done",
        because="user: 'the harbour is closed'", rejected="a ferry",
    )
    for fts in ("1", "0"):
        with repo_dir() as repo:
            os.environ["RK_INDEX_FTS"] = fts
            fixture(repo)
            put(repo, [said])
            con: sqlite3.Connection = rkindex.open_index(repo)
            try:
                assert ids(search_query.search(con, "harbour")) == ["D-6"], fts
                assert ids(search_query.search(con, "ferry")) == ["D-6"], fts
                if rkindex.backend(con) == "fts5":  # as rk 0.3.8 left it
                    con.execute("INSERT INTO fts(fts) VALUES ('delete-all')")
                con.execute("PRAGMA user_version = 11")
            finally:
                con.close()
            con = rkindex.open_index(repo)
            try:
                assert ids(search_query.search(con, "harbour")) == ["D-6"], fts
                assert con.execute("PRAGMA user_version").fetchone()[0] == 16
            finally:
                con.close()


# ---- item 4: file and related lookups, session reads -------------------------


def test_about_file_inforce() -> None:
    """R7: only decisions in force that name the file or reach it through a
    linked entry; the replaced one is absent."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            hits: list[Any] = search_query.about_file(con, "src/a.py")
            # pinned D-2 (via a task) outranks D-4, which names the file itself
            assert ids(hits) == ["D-2", "D-4", "D-1"], ids(hits)
            assert all(h.type == "decision" and h.status == "done" for h in hits)
            assert all(h.terms == ("=src/a.py",) for h in hits), hits
            assert [h.why for h in hits] == ["via T-1", "ref", "via T-2"]
            assert near(hits[1].rel, 1.0) and near(hits[1].score, 1.25)
            assert near(hits[0].rel, 0.6) and near(hits[0].score, 0.6 * 2.35)
            every: list[Any] = search_query.about_file(con, "src/a.py", inforce=False)
            assert ids(every) == ["D-2", "D-4", "D-3", "T-1", "T-2", "D-1"], ids(every)
            # the old name of a renamed file, a ref with a :line suffix
            assert ids(search_query.about_file(con, "src/old.py")) == ["D-2"]
            assert ids(search_query.about_file(con, "src/old.py", inforce=False)) == [
                "D-2", "T-1"
            ]
            assert ids(search_query.about_file(con, "docs/spec.md", inforce=False)) == [
                "D-2", "T-1"
            ]
            # the same file said in other ways: ./, backslashes, absolute in the
            # repo, absolute in another checkout (a worktree)
            want: list[str] = ["D-2", "D-4", "D-1"]
            assert ids(search_query.about_file(con, "./src/a.py")) == want
            assert ids(search_query.about_file(con, "src\\a.py")) == want
            assert ids(search_query.about_file(con, str(repo / "src" / "a.py"))) == want
            got: list[Any] = search_query.about_file(con, "/elsewhere/wt/src/a.py")
            assert ids(got) == want and got[0].terms == ("=src/a.py",)
            assert search_query.about_file(con, "src/none.py") == []
            assert search_query.about_file(con, "/elsewhere/a.py") == []  # a bare name
            assert search_query.about_file(con, "") == []
        finally:
            con.close()


def says(con: sqlite3.Connection) -> set[tuple[object, ...]]:
    return {
        tuple(r)
        for r in con.execute(
            "SELECT src, dst FROM links WHERE kind = 'says-replaces'"
        )
    }


def test_suspects() -> None:
    """A decision whose title, note or desc says it replaces D-n while D-n is
    still in force: a `says-replaces` link and a pair in suspects()."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [] and says(con) == set()
            put(repo, [
                add(20, "D-6", "decision", "indent with two spaces; replaces D-1",
                    "done", owner="user"),
                add(21, "D-7", "decision", "viewer is green", "done",
                    desc="This supersedes D-5 for the viewer."),
                add(22, "D-8", "decision", "one file again", "done",
                    note="overriding D-3, see the talk"),  # D-3 is not in force
                add(23, "T-9", "task", "tidy up", "open",
                    note="DELIVERABLE: a note; replaces D-2"),  # no decision
                add(24, "D-9", "decision", "about D-2 and how D-4 replaced things",
                    "done"),  # names ids, claims nothing
            ])
            assert rkindex.sync(con, repo) == "tail"
            assert says(con) == {("D-6", "D-1"), ("D-7", "D-5"), ("D-8", "D-3")}
            # (still in force, says it replaces it), the oldest old one first
            assert search_query.suspects(con) == [("D-1", "D-6"), ("D-5", "D-7")]
            assert dump(con) == fresh_dump(repo)
            put(repo, [  # the lead settles the first pair, drops the second claim
                ev(25, "set", "D-1", {"status": "superseded", "superseded_by": "D-6"}),
                ev(26, "set", "D-7", {"desc": "The viewer is green."}),
            ])
            assert rkindex.sync(con, repo) == "tail"
            assert search_query.suspects(con) == []
            assert says(con) == {("D-6", "D-1"), ("D-8", "D-3")}
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


def test_suspects_wording() -> None:
    """blind1 F2 (a): more ways a decision says it replaces another one."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "two spaces instead of the tabs of D-1",
                "done"),
            add(21, "D-7", "decision", "viewer is green (was D-5)", "done"),
            add(22, "D-8", "decision", "big ledgers get one file", "done",
                note="D-2 no longer holds for big ledgers"),
            add(23, "D-9", "decision", "one layout for all", "done",
                desc="Replacing D-2 and D-4 in one go."),
            # none of these is a claim
            add(24, "D-10", "decision", "kept as is; replaced by D-2 later", "done"),
            add(25, "D-11", "decision", "tabs stay", "done",
                desc="This replaces nothing. D-5 stays."),
            add(26, "D-12", "decision", "replaces T-1 in D-4", "done"),
            add(27, "D-13", "decision", "layout as before", "done",
                note="no longer as D-4 said"),
            add(28, "D-14", "decision", "D-13 was right, D-5 was fine", "done"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [
                ("D-1", "D-6"), ("D-2", "D-8"), ("D-2", "D-9"), ("D-4", "D-9"),
                ("D-4", "D-13"), ("D-5", "D-7"),
            ], search_query.suspects(con)
        finally:
            con.close()


def test_suspects_not_for_a_denied_claim() -> None:
    """crit1 N1: "does not replace D-1" is the opposite of a claim. A not, n't,
    never, no or without before the verb (in the same clause) is no
    says-replaces link."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "changelog format: one line per release",
                "done", desc="Keep it short; this does not replace D-1, which holds."),
            add(21, "D-7", "decision", "tabs never supersede D-4", "done"),
            add(22, "D-8", "decision", "layout note", "done",
                note="checked: no longer replaces D-2"),
            add(23, "D-9", "decision", "colours", "done",
                desc="It doesn't override D-5 and won't ever replace D-4."),
            add(24, "D-10", "decision", "spacing", "done",
                desc="A new rule without replacing D-1."),
            # still claims: no denial, or the denial is in another sentence
            add(25, "D-11", "decision", "this now replaces D-1", "done"),
            add(26, "D-12", "decision", "margins", "done",
                desc="Not final. Replaces D-2."),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [("D-1", "D-11"), ("D-2", "D-12")], (
                search_query.suspects(con))
        finally:
            con.close()


def test_suspects_need_explicit_wording() -> None:
    """DB-138 (crit1 R1): a denial anywhere in the clause before the verb is
    no claim, and neither is a cause ("no longer needed because D-n", "the
    trigger was D-n", "with D-n we no longer ..."). Unclear wording is no
    replacement (D-244): showing an older rule once too often beats hiding it,
    so the false denial "not only replaces D-1 but also D-2" is accepted."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "changelog format", "done",
                desc="This does not in any way replace D-1."),
            add(21, "D-7", "decision",
                "The lint hook is no longer needed because D-2 keeps agents off main",
                "done"),
            add(22, "D-8", "decision", "hook timing", "done",
                note="the trigger was D-4, see the talk"),
            add(23, "D-9", "decision", "with D-5 we no longer hold a weekly review",
                "done"),
            add(24, "D-10", "decision", "not only replaces D-1 but also D-2",
                "done"),  # the accepted false denial
            add(25, "D-11", "decision", "spacing", "done",
                desc="This does not (in any way) replace D-4."),
            # still claims: no denial, or the denial is after the verb, in an
            # earlier sentence, or before the parenthesis the claim stands in
            add(26, "D-12", "decision", "Replaces D-1.", "done"),
            add(27, "D-13", "decision",
                "Planning goes back to the architect role (supersedes D-2)", "done"),
            add(28, "D-14", "decision", "new layout", "done",
                desc="D-14 replaces D-4, which never worked"),
            add(29, "D-15", "decision", "tabs", "done",
                desc="We did not agree before. This replaces D-5."),
            add(30, "D-16", "decision", "agents never push to main (replaces D-1)",
                "done"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [
                ("D-1", "D-12"), ("D-1", "D-16"), ("D-2", "D-13"), ("D-4", "D-14"),
                ("D-5", "D-15"),
            ], search_query.suspects(con)
        finally:
            con.close()


def test_suspects_not_for_unclear_or_quoted_wording() -> None:
    """T-242 (crit1 v4, DB-139..DB-143): "instead of / rather than replacing
    D-n", a denial before an "e.g.", a question or condition, a wording in
    quotes and "instead of <-ing> D-n" are no claim (D-244); "replaces the
    rule of D-n" and an apostrophe inside a word still leave a claim."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "Keep the review step instead of replacing D-1",
                "done"),
            add(21, "D-7", "decision", "spacing", "done",
                desc="This does not, e.g. for hotfixes, replace D-2."),
            add(22, "D-8", "decision", "Should this replace D-4? Undecided", "done"),
            add(23, "D-9", "decision", "hooks", "done",
                note="if this replaces D-5 we lose X"),
            add(24, "D-10", "decision", "explicit wording only", "done",
                desc="An explicit wording such as 'supersedes D-1' is reliable."),
            add(25, "D-11", "decision", "tabs", "done",
                desc="Go on instead of waiting for D-2; rather than replacing D-4."),
            # still claims
            add(26, "D-12", "decision", "margins", "done",
                desc="This replaces the rule of D-1."),
            add(27, "D-13", "decision", "No force pushes; this replaces D-2", "done"),
            add(28, "D-14", "decision", "Squash merges only (supersedes D-4)",
                "done"),
            add(29, "D-15", "decision", "colours", "done",
                desc="It doesn't matter what D-5's text says; this replaces D-5."),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [
                ("D-1", "D-12"), ("D-2", "D-13"), ("D-4", "D-14"), ("D-5", "D-15"),
            ], search_query.suspects(con)
        finally:
            con.close()


def test_suspects_not_across_fields() -> None:
    """T-248 (DB-145): a claim does not run from the title into the note (the
    add-time note reads each field alone, so the index does too); one inside
    a field still counts. "From May on" names the month (DB-146)."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "Panels for the viewer, replacing", "done",
                note="D-4 as a whole"),
            add(21, "D-7", "decision", "Tabs of D-5", "done",
                note="no longer hold since panels came"),
            # still claims
            add(22, "D-8", "decision", "panels", "done",
                note="Panels for the viewer, replacing D-1 as a whole"),
            add(23, "D-9", "decision", "From May on, panels replace D-2", "done"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [("D-1", "D-8"), ("D-2", "D-9")], (
                search_query.suspects(con))
        finally:
            con.close()


def test_suspects_may_quote_passive() -> None:
    """T-250: Title Case "May" is no month (DB-154), a quote runs across a
    clause end on its line (crit1 fix2 F1), "was replaced in practice by D-n"
    claims nothing, also over a line end (DB-147, F2)."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-6", "decision", "Panels May Replace D-1 Later", "done"),
            add(21, "D-7", "decision", "rock", "done",
                desc="The note 'Done. This replaces D-2' was wrong."),
            add(22, "D-8", "decision", "tabs", "done",
                desc="This was replaced in practice by D-5."),
            add(23, "D-9", "decision", "spaces", "done",
                note="replaced in\npractice by D-4"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert search_query.suspects(con) == [], search_query.suspects(con)
        finally:
            con.close()


def test_chains() -> None:
    """blind1 F2 (b): decisions in force whose titles start with the same
    words are one subject; every older one is a suspect of the newest.
    Releases and short or numbered prefixes are no chain."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [
            add(20, "D-20", "decision", "core session that moves dev: the first",
                "done"),
            add(21, "D-21", "decision", "core session that moves dev: the second",
                "done", owner="user"),
            add(22, "D-22", "decision", "Core session that moves DEV - the third",
                "done"),
            add(23, "D-23", "decision", "core session that moves dev: the zeroth",
                "superseded"),
            add(24, "T-20", "task", "core session that moves dev: write it down",
                "open", note="n"),
            # one-off records: a version or a commit hash follows the prefix
            add(25, "D-24", "decision", "the kit goes out to main as 1.2.0 today",
                "done"),
            add(26, "D-25", "decision", "the kit goes out to main as 1.3.0 today",
                "done"),
            add(27, "D-26", "decision", "main moved to the squash commit abc1234",
                "done"),
            add(28, "D-27", "decision", "main moved to the squash commit def5678",
                "done"),
            # four words but short; and two milestones
            add(29, "D-28", "decision", "rk ui stage 1 layout is a list", "done"),
            add(30, "D-29", "decision", "rk ui stage 1 ships no docs", "done"),
            add(31, "D-30", "decision", "ship the new kit to the users: first",
                "done", milestone="1.0"),
            add(32, "D-31", "decision", "ship the new kit to the users: second",
                "done", milestone="1.1"),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            def stored() -> set[tuple[object, ...]]:
                return {
                    tuple(r)
                    for r in con.execute(
                        "SELECT src, dst FROM links WHERE kind = 'chain'"
                    )
                }

            # (older one in force, the newest of its subject), oldest first
            assert search_query.chains(con) == [("D-20", "D-22"), ("D-21", "D-22")], (
                search_query.chains(con)
            )
            assert stored() == {("D-22", "D-20"), ("D-22", "D-21")}
            assert search_query.suspects(con) == []  # wording is the other list
            assert con.execute(
                "SELECT cited FROM entries WHERE id = 'D-20'"
            ).fetchone()[0] == 0  # a chain is no citation
            put(repo, [
                add(40, "D-32", "decision", "core session that moves dev: fourth",
                    "done"),
            ])
            assert rkindex.sync(con, repo) == "tail"
            assert search_query.chains(con) == [
                ("D-20", "D-32"), ("D-21", "D-32"), ("D-22", "D-32")
            ]
            assert dump(con) == fresh_dump(repo)
            put(repo, [  # the lead settles two of them
                ev(41, "set", "D-20", {"status": "superseded"}),
                ev(42, "set", "D-21", {"status": "superseded"}),
            ])
            assert rkindex.sync(con, repo) == "tail"
            assert search_query.chains(con) == [("D-22", "D-32")]
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


def test_suspects_on_given_ledger() -> None:
    """RK_TEST_LEDGER=<a ledger.jsonl copy>: prints how many pairs each rule
    finds and RK_TEST_SHOW (default 5) of each, for a look at false chains.
    Skipped when the variable is unset."""
    given: str = os.environ.get("RK_TEST_LEDGER", "")
    if not given:
        return
    show: int = int(os.environ.get("RK_TEST_SHOW", "5"))
    with repo_dir() as repo:
        (repo / "pm" / "ledger.jsonl").write_bytes(Path(given).read_bytes())
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            def title(eid: str) -> str:
                got: dict[str, object] | None = rkindex.entry(con, eid)
                return str(got["title"])[:60] if got else "?"

            for name, pairs in (
                ("says-replaces", search_query.suspects(con)),
                ("chain", search_query.chains(con)),
            ):
                print(f"  {name}: {len(pairs)} pairs (old in force <- new)")
                for old, new in pairs[:show]:
                    print(f"    {old} {title(old)!r} <- {new} {title(new)!r}")
        finally:
            con.close()


def test_cited_counts_and_weight() -> None:
    """`cited` = entries that link to it; it weighs 0.1 each, 5 at most."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            def cited() -> dict[str, int]:
                return {
                    r["id"]: r["cited"]
                    for r in con.execute("SELECT id, cited FROM entries WHERE cited")
                }

            assert cited() == {"D-1": 1, "D-2": 1, "D-3": 1, "T-1": 1}, cited()
            put(repo, [
                add(20 + k, f"T-{10 + k}", "task", f"paint step {k}", "open",
                    note="n", links=["D-5", "D-5"])
                for k in range(7)
            ])
            assert rkindex.sync(con, repo) == "tail"
            assert cited()["D-5"] == 7 and cited()["D-2"] == 1
            top: Any = search_query.search(con, "viewer colour")[0]
            assert top.id == "D-5" and near(top.score, 1.0 + 0.25 + 0.5), top
            put(repo, [ev(30, "set", "T-10", {"links": ["D-2"]})])  # moves a link
            assert rkindex.sync(con, repo) == "tail"
            assert cited()["D-5"] == 6 and cited()["D-2"] == 2
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


def test_session_reads() -> None:
    with index() as con:
        rows: list[sqlite3.Row] = search_query.session_events(con, S2)
        assert [r["line"] for r in rows] == [14, 13, 12, 11, 10], [
            r["line"] for r in rows
        ]
        top: sqlite3.Row = rows[0]
        assert (top["id"], top["ev"], top["status"], top["sid"]) == (
            "T-2", "set", "done", S2
        )
        assert (top["title"], top["type"]) == ("document the splitter", "task")
        assert rows[2]["keys"] == "pin" and rows[2]["id"] == "D-2"
        assert [r["line"] for r in search_query.session_events(con, S2, limit=2)] == [
            14, 13
        ]
        assert search_query.session_events(con, "sess-none") == []
        assert search_query.session_events(con, "") == []  # lines without a session
        assert search_query.claimed_stage(con, S1) == "S-1"
        assert search_query.claimed_stage(con, S2) == ""
        assert search_query.claimed_stage(con, "") == ""


# ---- item 5: shown, the cheap fresh path, locks, concurrent sessions ----------


def test_shown_survives_rebuild() -> None:
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            keys: list[str] = ["e:D-2", "e:D-4", "f:src/a.py"]
            assert rkindex.shown(con, S1, keys) == set()
            rkindex.mark_shown(con, S1, ["e:D-2", "f:src/a.py"])
            rkindex.mark_shown(con, S1, ["e:D-2"])  # again: no error, one row
            rkindex.mark_shown(con, S2, ["e:D-4", "focus", "q:0a1b2c3d4e5f"])
            assert rkindex.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            assert rkindex.shown(con, S2, keys + ["focus", "q:0a1b2c3d4e5f"]) == {
                "e:D-4", "focus", "q:0a1b2c3d4e5f"
            }
            assert rkindex.shown(con, S1, []) == set()
            old: str = "2020-01-01T00:00:00+00:00"
            con.execute("INSERT INTO shown VALUES ('sess-old', 'e:D-1', ?)", (old,))
            rkindex.rebuild(con, repo)
            assert rkindex.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            assert rkindex.shown(con, "sess-old", ["e:D-1"]) == set()  # > 30 days
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            assert rkindex.sync(con, repo) in ("tail", "rebuild")
            assert rkindex.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            con.execute("PRAGMA user_version = 99")  # an index of another schema
        finally:
            con.close()
        con = rkindex.open_index(repo)
        try:
            assert con.execute("PRAGMA user_version").fetchone()[0] == rkindex.SCHEMA
            assert dump(con) == fresh_dump(repo)
            assert rkindex.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            rkindex.forget_shown(con, S1)
            assert rkindex.shown(con, S1, keys) == set()
            assert rkindex.shown(con, S2, keys) == {"e:D-4"}
        finally:
            con.close()
        os.environ["RK_INDEX_DIR"] = str(repo / "pm" / "ledger.jsonl")  # a file
        con = rkindex.open_index(repo)
        try:  # in memory: works for the life of the connection
            assert rkindex.is_memory(con)
            rkindex.mark_shown(con, S1, ["e:D-2"])
            assert rkindex.shown(con, S1, keys) == {"e:D-2"}
        finally:
            con.close()


FRESH_PROBE: str = """
import builtins, io, os, sys
from pathlib import Path
repo = Path(sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[2]).parents[4]))
from research_kit.scripts.ledger.search import index as mod, query
target = os.path.realpath(repo / "pm" / "ledger.jsonl")
def guarded(real):
    def call(file, *a, **k):
        if isinstance(file, (str, bytes, os.PathLike)):
            if os.path.realpath(os.fsdecode(file)) == target:
                raise AssertionError("ledger opened")
        return real(file, *a, **k)
    return call
builtins.open = io.open = guarded(io.open)
os.open = guarded(os.open)
con = mod.open_index(repo)
assert [h.id for h in query.search(con, "splitting the ledgers")][:1] == ["D-2"]
assert [h.id for h in query.about_file(con, "src/a.py")][:1] == ["D-2"]
assert mod.sync(con, repo) == "fresh"
assert not mod.is_memory(con)
loaded = [  # a folder may be there, a file of it not
    n for n, m in sys.modules.items() if m not in (mod, query)
    and n.startswith("research_kit.scripts.ledger.") and not hasattr(m, "__path__")
]
assert not loaded, loaded
print("fresh ok")
"""


def test_fresh_query_skips_ledger() -> None:
    """R13: on a fresh index a query loads no ledger module and only stats the
    ledger file; after an append the same probe does read it (the control)."""
    with repo_dir() as repo:
        fixture(repo)
        rkindex.open_index(repo).close()
        argv: list[str] = [
            sys.executable, "-I", "-c", FRESH_PROBE, str(repo),
            str(stand.SCRIPTS / "ledger" / "search" / "index.py"),
        ]
        r: subprocess.CompletedProcess[str] = subprocess.run(
            argv, capture_output=True, text=True
        )
        assert r.returncode == 0 and r.stdout == "fresh ok\n", (r.stdout, r.stderr)
        put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
        r = subprocess.run(argv, capture_output=True, text=True)
        assert r.returncode != 0 and "ledger opened" in r.stderr, (r.stdout, r.stderr)


def test_locked_index_goes_stale() -> None:
    """Another session holds the write lock: sync says 'stale' and the old
    rows still answer; an open on a built index does the same."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        other: sqlite3.Connection = sqlite3.connect(
            db_file(con), isolation_level=None
        )
        try:
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            other.execute("BEGIN IMMEDIATE")
            assert rkindex.sync(con, repo) == "stale"
            assert ids(search_query.search(con, "splitting the ledgers"))[0] == "D-2"
            assert rkindex.entry(con, "D-6") is None
            late: sqlite3.Connection = rkindex.open_index(repo)
            try:
                assert not rkindex.is_memory(late)
                assert rkindex.entry(late, "D-6") is None
                rkindex.mark_shown(late, S1, ["e:D-2"])  # lost, not raised
            finally:
                late.close()
            other.execute("ROLLBACK")
            assert rkindex.sync(con, repo) == "tail"
            assert rkindex.entry(con, "D-6") is not None
        finally:
            other.close()
            con.close()


def test_a_busy_index_of_another_rk_is_not_read() -> None:  # T-748
    """Another session holds the write lock on an index that another version built, so
    its rows may have fields this rk does not know: the answer comes from the ledger."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        other: sqlite3.Connection = sqlite3.connect(
            db_file(con), isolation_level=None
        )
        con.close()
        try:
            other.execute("UPDATE meta SET value = '9.9.9' WHERE key = 'kit'")
            other.execute("BEGIN IMMEDIATE")
            con = rkindex.open_index(repo)
            assert rkindex.is_memory(con)
            assert rkindex.entry(con, "D-2") is not None
        finally:
            other.close()
            con.close()


def test_another_field_of_an_entry_needs_another_schema() -> None:  # T-748
    """The index holds every field of an entry. Two states of rk with one version number
    (the installed one, and one that is being written) tell their rows apart by SCHEMA
    alone: who changes the fields raises it, and then both values here."""
    names: str = " ".join(f.name for f in dataclasses.fields(model.Entry))
    assert (rkindex.SCHEMA, names) == (
        16,
        "id type title status owner stage note links refs created updated extra lines "
        "started desc files branch commits claim unclaimed",
    )


# ---- entries one by one: core/book.py ----------------------------------------


def _later(n: int, kind: str, eid: str, f: dict[str, object]) -> dict[str, object]:
    """A line of rk 0.3.9 at minute `n` of a day after every repair, which has the time
    of today."""
    ts: str = f"2099-01-01T{n // 60:02d}:{n % 60:02d}:00+00:00"
    return {**ev(n, kind, eid, f), "ts": ts, "kit": "0.3.9"}


def _new_entry(rng: random.Random, state: Any, n: int) -> dict[str, object]:
    """An add line; one in four takes a number that is in use, as another computer
    does."""
    prefix, typ = rng.choice(
        [("T", "task"), ("D", "decision"), ("DB", "debt"), ("S", "stage")]
    )
    eid: str = model.next_id(dict(state), prefix)
    if rng.random() < 0.25:
        eid = rng.choice([x for x in state if x.startswith(f"{prefix}-")] or [eid])
    title: str = f"{n:02d}-software-x{n}" if typ == "stage" else f"it's number {n}"
    f: dict[str, object] = {
        "type": typ, "title": title, "note": "", "refs": [f"docs/{n}.md"],
        "status": "done" if typ == "decision" else "open", "owner": "lead",
        "stage": "S-1", "links": rng.sample(list(state), 1),
    }
    if rng.random() < 0.3:
        f["legacy_id"] = f"it's {n}"
    return _later(n, "add", eid, f)


def _change(rng: random.Random, state: Any, n: int) -> dict[str, object]:
    """A line that changes an entry or claims a stage; half of them say in `on` which
    entry they mean."""
    stages: list[str] = [x.id for x in state.values() if x.type == "stage"]
    if rng.random() < 0.25:
        return _later(n, "claim", rng.choice(stages),
                      {"session": rng.choice([S1, S2, ""])})
    eid: str = rng.choice(list(state))
    f: dict[str, object] = rng.choice([
        {"status": rng.choice(["open", "running", "done", "shelved"])},
        {"note": f"note {n}"}, {"links": rng.sample(list(state), 1)},
        {"fixes": "DB-1"}, {"pin": True}, {"superseded_by": "D-1"},
    ])
    line: dict[str, object] = _later(n, "set", eid, f)
    if rng.random() < 0.5:
        line["on"] = {eid: state.uid(eid)[:8]}
    return line


def _with_piece(rng: random.Random, state: Any, lines: list[str], n: int) -> str:
    """The ledger with one more line, not by this rk: mostly at its end, else where git
    may put it, late by its time, or a second time."""
    make: Callable[..., dict[str, object]] = rng.choice([_new_entry, _change])
    late: int = rng.randint(1, 30) if rng.random() < 0.15 else 0
    line: str = json.dumps(make(rng, state, max(0, n - late)))
    if rng.random() < 0.05:
        line = rng.choice(lines)
    at: int = rng.randint(1, len(lines)) if rng.random() < 0.15 else len(lines)
    return "\n".join([*lines[:at], line, *lines[at:]]) + "\n"


def _put_piece(rng: random.Random, repo: Path, n: int) -> None:
    """Writes the next `_with_piece` that the reader of the lines does not refuse, as it
    does a change above the add of its entry."""
    path: Path = repo / "pm" / "ledger.jsonl"
    state: Any = ledger_store.load(repo)
    while True:
        text: str = _with_piece(rng, state, path.read_text().splitlines(), n)
        try:
            ledger_store.repaired(text.encode("ascii"))
        except model.LedgerError:
            continue
        path.write_text(text)
        return


def _same_as_the_fold(repo: Path) -> None:
    """What `load` gives is a Book, and it says of every entry, in the same order, and
    to each question of core/model.py, what the folded lines say."""
    all_at_once: Any = ledger_store.load(repo)
    one_by_one: Any = ledger_store.load(repo)
    want: dict[str, Any] = dict(model.fold(ledger_store.read_events(repo)))
    assert isinstance(one_by_one, ledger_book.Book), type(one_by_one)
    assert list(all_at_once.items()) == list(want.items())
    # the order of the keys too: rk list --json prints them as they come
    assert [str(x) for x in all_at_once.values()] == [str(x) for x in want.values()]
    assert (list(one_by_one), len(one_by_one)) == (list(want), len(want))
    assert all(one_by_one[x] == want[x] for x in reversed(want))
    for prefix in ("T", "D", "DB", "S", "X"):
        assert model.next_id(one_by_one, prefix) == model.next_id(want, prefix), prefix
    for sid in (S1, S2, ""):
        assert model.claimed_stage(one_by_one, sid) == model.claimed_stage(want, sid)
    assert model._max_nn(one_by_one) == model._max_nn(want)
    names: set[str] = {str(x.extra.get("legacy_id", "")) for x in want.values()}
    for x in want.values():
        names |= {x.title, x.title.split("-")[0]}
    for name in names:
        got: list[Any] = model.matches(one_by_one, name)
        assert got == model.matches(want, name), name
    in_force: list[str] = [
        x.id for x in want.values() if (x.type, x.status) == ("decision", "done")
    ]
    last: Any = ledger_book.some(one_by_one, ledger_book.LAST_DECISIONS)
    assert list(last) == in_force[-5:]
    for eid, uid in ledger_book._uids_of(repo).items():
        assert ledger_book.uid_of(repo, one_by_one, eid) == uid, eid
        assert ledger_book.entry_of(repo, one_by_one, uid) == eid


def test_a_book_equals_the_fold() -> None:
    """After a build and after each of 40 random pieces of a ledger, with double numbers
    and lines of rk 0.3.9 between them."""
    how: set[str] = set()
    for seed in range(3):
        rng: random.Random = random.Random(seed)
        with repo_dir() as repo:
            fixture(repo)
            _same_as_the_fold(repo)
            ledger_store.REPAIRS.start()
            try:
                for n in range(1, 41):
                    _put_piece(rng, repo, n)
                    con: sqlite3.Connection = rkindex.open_index(repo, sync=False)
                    how.add(rkindex.sync(con, repo))
                    con.close()
                    _same_as_the_fold(repo)
            finally:
                ledger_store.REPAIRS.stop()
                said: list[str] = ledger_store.REPAIRS.take()
            assert said, "no number was double"
    assert {"tail", "rebuild"} <= how, how


def test_a_moved_entry_keeps_its_fixed_id() -> None:
    """The id is made of the add line as it stands in the file, where the entry has its
    old number; a folded state answers the same as a Book."""
    with repo_dir() as repo:
        fixture(repo)
        other: dict[str, object] = add(20, "T-1", "task", "from B", "open")
        with (repo / "pm" / "ledger.jsonl").open("a") as fh:
            fh.write(json.dumps(other) + "\n")
        ledger_store.REPAIRS.start()
        try:
            state: Any = ledger_store.load(repo)
        finally:
            ledger_store.REPAIRS.stop()
            ledger_store.REPAIRS.take()
        assert state["T-3"].title == "from B"
        for given in (state, dict(state)):
            uid: str = ledger_book.uid_of(repo, given, "T-3")
            assert uid == model.line_key(other)
            assert ledger_book.entry_of(repo, given, uid) == "T-3"
            assert ledger_book.entry_of(repo, given, "0" * 16) == ""
        about: list[Any] = ledger_book.lines_of(repo, ["T-3"])["T-3"]
        assert [ev["ev"] for _, ev in about] == ["add", "renumber"], about


def test_load_while_the_index_is_held() -> None:
    """Another program writes the index, which lacks the newest line: the entries come
    from the lines, all of them; afterwards from the index again."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        other: sqlite3.Connection = sqlite3.connect(db_file(con), isolation_level=None)
        con.close()
        try:
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            for lock in ("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"):
                other.execute(lock)
                state: Any = ledger_store.load(repo)
                assert not isinstance(state, ledger_book.Book)
                assert list(state)[-1] == "D-6" and len(state) == 10
                other.execute("ROLLBACK")
        finally:
            other.close()
        _same_as_the_fold(repo)


def test_load_refuses_a_broken_ledger() -> None:
    """A line that is not whole, at the end or in the middle, is refused as ever: the
    index, which waits for the rest of a last line, does not answer in its place."""
    with repo_dir() as repo:
        fixture(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        ledger_store.load(repo)
        whole: str = path.read_text()
        for text, line in ((whole + '{"ts": "2026', 16), ('{"ts"\n' + whole, 1)):
            path.write_text(text)
            try:
                ledger_store.load(repo)
            except model.LedgerError as err:
                assert f"ledger.jsonl:{line}:" in str(err), err
            else:
                raise AssertionError(f"line {line} is broken")


def test_an_edit_in_the_middle_is_seen_behind_a_new_line() -> None:
    """A line changed by hand in its length, then a line at the end, and only then the
    index is read."""
    with repo_dir() as repo:
        fixture(repo)
        ledger_store.load(repo)
        path: Path = repo / "pm" / "ledger.jsonl"
        path.write_text(path.read_text().replace("use tabs for", "use dots for"))
        put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
        assert ledger_store.load(repo)["D-1"].title.startswith("use dots for")
        _same_as_the_fold(repo)


def test_a_book_stays_as_it_was_opened() -> None:
    """What another rk writes meanwhile is not in it, in entries read before and after."""
    with repo_dir() as repo:
        fixture(repo)
        state: Any = ledger_store.load(repo)
        put(repo, [
            ev(20, "set", "D-1", {"title": "changed"}),
            add(21, "T-3", "task", "new", "open"),
        ])
        assert ledger_store.load(repo)["D-1"].title == "changed"
        assert state["D-1"].title.startswith("use tabs")
        assert "T-3" not in state and len(state) == 9
        assert model.next_id(state, "T") == "T-3"


def test_changes_on_top_of_a_book() -> None:
    """A layer has them, also in a part whose condition they do not meet; the book does
    not."""
    with repo_dir() as repo:
        fixture(repo)
        state: Any = ledger_store.load(repo)
        now: Any = ledger_book.layer(state)
        now["T-1"] = dataclasses.replace(state["T-1"], title="changed")
        now["T-7"] = dataclasses.replace(state["T-1"], id="T-7")
        assert state["T-1"].title == "build the splitter" and "T-7" not in state
        assert list(now) == [*state, "T-7"] == [x.id for x in now.values()]
        assert now["T-1"].title == "changed" and now["D-1"] is state["D-1"]
        assert model.next_id(now, "T") == "T-8"
        stages: Any = ledger_book.some(now, ledger_book.STAGES)
        assert list(stages) == ["S-1", "T-1", "T-7"] and "D-1" in stages


def test_a_command_says_how_many_entries_it_fetched() -> None:
    """`fetched` counts each entry once, however often a command asks for it."""
    with repo_dir() as repo:
        fixture(repo)
        assert ledger_lines.fetched(repo, "list", "--all") == 9
        assert ledger_lines.fetched(repo, "index", "status") == 0


def daily_events(closed: int) -> list[dict[str, object]]:
    """The fixture, a pinned correction, a planned stage, a debt that a task repairs
    and open tasks, then done tasks that nothing links: 200 entries and `closed`."""
    return [
        *fixture_events(),
        add(30, "D-7", "decision", "answer briefly", "done", owner="user",
            desc="Short.", because="too long", pin=True, corrections_list=True),
        add(31, "S-2", "stage", "beta", "planned", stage="", queue="1"),
        add(32, "DB-2", "debt", "a leak", "open"),
        add(33, "T-3", "task", "stop the leak", "open", fixes="DB-2", links=["D-1"]),
        *(add(40, f"T-{k}", "task", f"open {k}", "open") for k in range(4, 24)),
        *(add(50, f"T-{k}", "task", f"done {k}", "done")
          for k in range(24, 191 + closed)),
    ]


def test_the_daily_calls_fetch_no_finished_entries() -> None:
    """What these calls read out of the index does not grow with the closed entries."""
    calls: tuple[tuple[str, ...], ...] = (
        ("list",), ("list", "--status", "planned"), ("doctor", "--start"),
        ("session-start",), ("show", "T-1", "D-1", "D-3", "DB-2"),
    )
    counts: list[list[int]] = []
    for closed in (0, 1800):
        with repo_dir() as repo:
            put(repo, daily_events(closed))
            assert len(ledger_store.load(repo)) == 200 + closed
            counts.append([ledger_lines.fetched(repo, *c) for c in calls])
    assert counts[0] == counts[1], dict(zip(calls, zip(*counts)))


def test_show_reads_the_ledger_once_for_all_its_entries() -> None:
    """Three ids cost no more readings of the file than one."""
    read: Any = ledger_store.read_events
    counts: list[int] = []

    def counted(repo: Path) -> Any:
        """The lines, and one more reading."""
        counts[-1] += 1
        return read(repo)

    with repo_dir() as repo:
        fixture(repo)
        ledger_store.load(repo)
        ledger_store.read_events = counted
        try:
            for ids in (["T-1"], ["T-1", "D-1", "D-3"]):
                counts.append(0)
                with contextlib.redirect_stdout(io.StringIO()):
                    assert ledger_cli.main(["show", *ids, "--repo", str(repo)]) == 0
        finally:
            ledger_store.read_events = read
    assert counts == [1, 1], counts


def test_show_counts_a_list_of_old_commits() -> None:
    """The list is printed as a number; --json and --field have it whole."""
    with repo_dir() as repo:
        fixture(repo)
        # longer than the 60 characters that a history line keeps of a value
        text: str = ", ".join(f"0123456789a{k}:T-{k}:{k}" for k in range(8))
        put(repo, [add(30, "E-1", "event", "old", "done", old_commits=text)])

        def said(*more: str) -> str:
            """What rk show prints."""
            out: io.StringIO = io.StringIO()
            with contextlib.redirect_stdout(out):
                assert ledger_cli.main(["show", "E-1", *more, "--repo",
                                        str(repo)]) == 0
            return out.getvalue()

        assert "old_commits: 8 commits" in said() and text not in said()
        assert text in said("--json") and text in said("--field", "old_commits")


def test_a_long_id_does_not_push_its_row_in_the_list() -> None:
    """The column after the id starts at one place in every row of rk list."""
    with repo_dir() as repo:
        fixture(repo)
        put(repo, [add(30, "DB-315", "debt", "a leak", "open")])
        out: io.StringIO = io.StringIO()
        with contextlib.redirect_stdout(out):
            assert ledger_cli.main(["list", "--all", "--repo", str(repo)]) == 0
        rows: list[re.Match[str]] = [
            m for line in out.getvalue().splitlines()
            if (m := re.match(r"[A-Z]+-\d+ +", line))
        ]
        assert len(rows) > 2 and len({m.end() for m in rows}) == 1, out.getvalue()


def test_an_index_without_a_table_is_an_error_and_no_traceback() -> None:
    """The commands of the ledger and those of the lookup name the index, exit code 1;
    after `rk index drop` they answer again."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        con.execute("DROP TABLE entries")
        con.close()

        def said(run: Callable[[list[str]], int], *argv: str) -> tuple[int, str]:
            """(exit code, what the command prints)."""
            out: io.StringIO = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc: int = run([*argv, "--repo", str(repo)])
            return rc, out.getvalue()

        for run, *argv in (
            (ledger_cli.main, "list"), (search_commands.main, "inforce")
        ):
            rc, text = said(run, *argv)
            assert rc == 1 and "error: the index: no such table" in text, (argv, text)
        assert said(search_commands.main, "index", "drop")[0] == 0
        assert said(ledger_cli.main, "list")[0] == 0


def test_doctor_names_what_the_index_says_otherwise() -> None:
    """rk doctor reads the lines, so it sees a row that does not fit them."""
    with repo_dir() as repo:
        fixture(repo)

        def said() -> str:
            """What rk doctor prints."""
            out: io.StringIO = io.StringIO()
            with contextlib.redirect_stdout(out):
                ledger_cli.main(["doctor", "--limit", "0", "--repo", str(repo)])
            return out.getvalue()

        assert "the index says" not in said()
        con: sqlite3.Connection = rkindex.open_index(repo)
        con.execute(
            "UPDATE entries SET json = replace(json, 'build the', 'break the') "
            "WHERE id = 'T-1'"
        )
        con.execute("DELETE FROM entries WHERE id = 'D-5'")
        con.close()
        lines: list[str] = [x for x in said().splitlines() if "the index says" in x]
        assert len(lines) == 2, lines
        assert "title of T-1" in lines[0] and "nothing of D-5" in lines[1], lines
        assert all("ledger-2.sqlite" in x for x in lines), lines


WORKERS: int = 4
ROUNDS: int = 50


def worker(repo: Path, k: int) -> int:
    """One session of test_concurrent_sync: append, open, query, mark. Prints
    how many of its opens fell back to memory."""
    # the test reads "rk waits" as the sign that this process is at the lock: rk
    # says it at once, and never gives up however long the others take to start
    usual_s: float = ledger_store.LOCK_SAY_S
    ledger_store.LOCK_SAY_S = 0.0
    ledger_store.LOCK_MAX_S = math.inf
    os.environ.pop("RK_HOOK_CALL", None)  # under a hook rk does not say it
    memory: int = 0
    for i in range(ROUNDS):
        put(repo, [
            add(i, f"T-{k}{i:03d}", "task", f"step {i} of plan {k}", "open",
                note="n", sid=f"w{k}")
        ])
        ledger_store.LOCK_SAY_S = usual_s  # only the first wait is the sign
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            search_query.search(con, "splitting the ledgers of the plan")
            search_query.about_file(con, "src/a.py")
            search_query.suspects(con)
            search_query.session_events(con, f"w{k}")
            rkindex.mark_shown(con, f"w{k}", [f"e:T-{i}"])
            memory += rkindex.is_memory(con)
        finally:
            con.close()
    print(memory)
    return 0


def test_concurrent_sync() -> None:
    """R18: 4 processes append and query 50 times each; no exception
    escapes; the index then equals a rebuild from scratch. They start while this
    process holds the ledger's lock: each must wait for it, and write nothing."""
    with repo_dir() as repo:
        fixture(repo)
        procs: list[subprocess.Popen[str]] = []

        def while_locked(state: object) -> list[dict[str, object]]:
            """Run by ledger_store.append under the lock; appends nothing itself."""
            before: bytes = (repo / "pm" / "ledger.jsonl").read_bytes()
            for k in range(1, WORKERS + 1):
                procs.append(subprocess.Popen(
                    [sys.executable, "-I", str(Path(__file__).resolve()),
                     "--worker", str(repo), str(k)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ))
            for p in procs:
                assert p.stderr is not None
                said: str = ""
                for line in iter(p.stderr.readline, ""):  # up to the sign, or its end
                    said += line
                    if line.startswith("rk waits for another rk"):
                        break
                else:  # no lock, or it died: what it said says why
                    raise AssertionError(
                        f"a writer did not wait for the ledger's lock: {said}"
                    )
            assert (repo / "pm" / "ledger.jsonl").read_bytes() == before
            return []

        try:
            ledger_store.append(repo, while_locked)
            # apart: rk says on stderr that it waits for the lock
            ends: list[tuple[int, str, str]] = [
                (p.returncode, out, err)
                for p in procs for out, err in [p.communicate()]
            ]
        finally:
            for p in procs:
                p.kill()  # nothing to do for one that has ended
                p.wait()
        assert all(code == 0 for code, _, _ in ends), ends
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            assert not rkindex.is_memory(con)
            n: int = con.execute("SELECT count(*) FROM entries").fetchone()[0]
            assert n == 9 + WORKERS * ROUNDS, n
            assert dump(con) == fresh_dump(repo)
            marks: int = con.execute("SELECT count(*) FROM shown").fetchone()[0]
            # a mark may lose a lock race or land in a memory fallback
            assert 0 < marks <= WORKERS * ROUNDS, (marks, ends)
            fell: int = sum(int(out) for _, out, _ in ends)
            print(f"  ({marks} of {WORKERS * ROUNDS} marks kept, {fell} opens "
                  "fell back to memory)")
        finally:
            con.close()


# ---- a damaged file, and paths with a # ---------------------------------------


def damage(file: Path, table: str) -> None:
    """Overwrite the first page of `table` in a closed index file."""
    con: sqlite3.Connection = sqlite3.connect(str(file))
    try:
        page: int = con.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)
        ).fetchone()[0]
        size: int = con.execute("PRAGMA page_size").fetchone()[0]
    finally:
        con.close()
    with file.open("r+b") as fh:
        fh.seek((page - 1) * size)
        fh.write(b"\x55" * size)


def test_damaged_table_is_built_anew() -> None:
    """A page that cannot be read, in any table: the next open deletes the file and
    builds it once more, on disk, and every reader gets the ledger's rows."""
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        file: Path = rkindex.index_dir(repo) / "ledger-2.sqlite"
        rkindex.open_index(repo).close()
        tables: list[str] = ["entries", "links", "files", "events", "shown", "vectors"]
        con: sqlite3.Connection = rkindex.open_index(repo)
        if rkindex.backend(con) == "fts5":
            tables += ["fts_data", "fts_docsize"]
        con.close()
        bad: list[str] = []
        for table in tables:
            damage(file, table)
            con = rkindex.open_index(repo)
            try:
                rkindex.mark_shown(con, S1, ["e:D-2"])
                if (
                    rkindex.is_memory(con) or dump(con) != want
                    or ids(
                        search_query.search(con, "splitting the ledgers")
                    )[:1] != ["D-2"]
                    or rkindex.shown(con, S1, ["e:D-2"]) != {"e:D-2"}
                ):
                    bad.append(table)
            except sqlite3.DatabaseError as e:
                bad.append(f"{table} ({e})")
            finally:
                con.close()
                file.unlink()  # the next table starts from a sound file
                rkindex.open_index(repo).close()
        assert not bad, bad


def test_busy_index_is_not_deleted() -> None:
    """Another session writes: its lock is no damage, the file and its marks stay."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_index(repo)
        rkindex.mark_shown(con, S1, ["e:D-2"])
        file: Path = Path(db_file(con))
        con.close()
        before: int = file.stat().st_ino
        other: sqlite3.Connection = sqlite3.connect(str(file), isolation_level=None)
        try:
            for lock in ("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"):
                for mode in ("WAL", "DELETE"):  # DELETE: here readers wait as well
                    other.execute(f"PRAGMA journal_mode = {mode}")
                    other.execute(lock)
                    assert not rkindex.damaged(repo), (lock, mode)
                    rkindex.open_index(repo).close()
                    other.execute("ROLLBACK")
        finally:
            other.close()
        assert file.stat().st_ino == before
        con = rkindex.open_index(repo)
        try:
            assert rkindex.shown(con, S1, ["e:D-2"]) == {"e:D-2"}
        finally:
            con.close()


def test_index_mended_by_another_session() -> None:
    """Two sessions find the same damage. The second one does not delete the file that
    the first has built meanwhile; while the first is at it, the second answers from
    memory."""
    if sys.platform == "win32":
        print("SKIP test_index_mended_by_another_session: Windows deletes no open file")
        return
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        rkindex.open_index(repo).close()
        file: Path = rkindex.index_dir(repo) / "ledger-2.sqlite"
        damage(file, "entries")
        real: Callable[[sqlite3.Connection], None] = rkindex._check
        built: list[int] = []

        def check(con: sqlite3.Connection) -> None:
            try:
                real(con)
            except sqlite3.DatabaseError:
                rkindex._check = real
                rkindex.open_index(repo).close()  # the first session
                built.append(file.stat().st_ino)
                raise

        rkindex._check = check
        try:
            con: sqlite3.Connection = rkindex.open_index(repo)
        finally:
            rkindex._check = real
        assert built == [file.stat().st_ino], "the new file is deleted"
        assert not rkindex.is_memory(con) and dump(con) == want
        con.close()
        damage(file, "entries")
        first: list[sqlite3.Connection] = []

        connect: Callable[[str], sqlite3.Connection] = rkindex._connect

        def late(target: str) -> sqlite3.Connection:
            """The damaged file; it looks sound, for the -wal file of the new index
            has every page."""
            rkindex._connect = connect
            opened: sqlite3.Connection = connect(target)
            first.append(rkindex.open_index(repo))
            return opened

        rkindex._connect = late
        try:
            con = rkindex.open_index(repo)
        finally:
            rkindex._connect = connect
        first[0].execute("PRAGMA wal_checkpoint(TRUNCATE)")  # now it has none
        first[0].close()
        assert not rkindex.is_memory(con) and dump(con) == want
        con.close()
        damage(file, "entries")
        with (file.parent / rkindex.MEND_FILE).open("ab+") as fh:
            assert ledger_store.try_lock(fh)
            con = rkindex.open_index(repo)
            assert rkindex.is_memory(con) and dump(con) == want
            con.close()
            assert rkindex.damaged(repo), "deleted beside the first session"
        con = rkindex.open_index(repo)
        assert not rkindex.is_memory(con) and dump(con) == want
        con.close()


def test_hash_in_a_path() -> None:
    """A # in a folder name is part of the path; only one in the last part starts an
    anchor, and there a file of that whole name comes first."""
    with repo_dir() as repo:
        put(repo, [
            add(0, "S-1", "stage", "01-software-alpha", "open", stage=""),
            add(1, "D-1", "decision", "indent by four", "done",
                refs=["src/C#/main.cs:12", "src/C#/notes.md#indent"]),
            add(2, "D-2", "decision", "one class per file", "done"),
            add(3, "T-1", "task", "build", "done", links=["D-2"],
                files=[frow("src/C#/main.cs"), frow("docs/F#.md")]),
            add(4, "D-3", "decision", "another folder", "done", refs=["src/C#/b.cs"]),
        ])
        con: sqlite3.Connection = rkindex.open_index(repo)
        try:
            refs: list[str] = [r["path"] for r in con.execute(
                "SELECT path FROM files WHERE kind = 'ref' ORDER BY path")]
            assert refs == ["src/C#/b.cs", "src/C#/main.cs", "src/C#/notes.md"], refs
            for path in ("src/C#/main.cs", "src/C#/main.cs#L3", "src/C#/main.cs:3",
                         str(repo / "src/C#/main.cs")):
                got: list[str] = ids(search_query.about_file(con, path))
                assert sorted(got) == ["D-1", "D-2"], (path, got)
            assert ids(search_query.about_file(con, "docs/F#.md")) == ["D-2"]
            assert ids(
                search_query.search(con, "look at docs/F#.md now")
            )[:1] == ["T-1"]
            assert ids(
                search_query.search(con, "look at src/C#/b.cs#top")
            )[:1] == ["D-3"]
        finally:
            con.close()


def main() -> int:
    if sys.argv[1:2] == ["--worker"]:
        return worker(Path(sys.argv[2]), int(sys.argv[3]))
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
