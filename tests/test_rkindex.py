#!/usr/bin/env python3
"""Tests for persistence/sqlite: the derived SQLite index of pm/ledger.jsonl (schema,
rebuild, sync, ranked search on both backends, file and related lookups, the
per-session shown table). Every test points RK_INDEX_DIR at a temp dir.
Run: python3 -I test_rkindex.py (prints PASS/FAIL per test)."""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import importlib.util
import itertools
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
from unittest import mock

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
model_change: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.change"
)
model_entry: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry"
)
ledger_store: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.jsonl.lock"
)
reading_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.reading"
)
repair_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.repair"
)
writing_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.writing"
)
ledger_book: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.book"
)
ledger_cli: ModuleType = importlib.import_module("research_kit.scripts.ledger.cli")
rkindex: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.database"
)
current_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.current"
)
hook_texts_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.hook_texts"
)
transform_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.persistence.sqlite.transform"
)
search_commands: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.cli"
)
search_query: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.search.query"
)
place_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.project.place"
)
change_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.change"
)
errors_mod: ModuleType = importlib.import_module("research_kit.scripts.ledger.errors")
naming_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.naming"
)
fold_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.fold"
)
stage_mod: ModuleType = importlib.import_module(
    "research_kit.scripts.ledger.core.entry_types.stage"
)

WEEKLY: str = "0123456789abcdef"  # the project id of a ledger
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
        ledger_lines.write(repo, [], WEEKLY)
        os.environ["RK_INDEX_DIR"] = str(Path(d).resolve() / "idx")
        try:
            yield repo
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


@contextlib.contextmanager
def opened_book(repo: Path) -> Iterator[Any]:
    """The Book of `repo` for a test that keeps it: it has the index open as long as
    somebody holds it, and here that ends with the block."""
    book: Any = reading_mod.load(repo)
    assert isinstance(book, ledger_book.Book), type(book)
    with contextlib.closing(book.source.con):
        yield book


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
    writing_mod.append(repo, lambda state: events)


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
            con: sqlite3.Connection = reading_mod.open_index(repo)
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
        reading_mod.open_index(repo).close()
        assert (repo / "pm" / ".index" / "ledger-2.sqlite").is_file()
        assert status() == before, status()
        assert not (repo / ".gitignore").exists(), "no tracked ignore file written"


def put_back(repo: Path, files: dict[str, bytes]) -> None:
    """Gives the files of the ledger the bytes `files`."""
    for name, data in files.items():
        (repo / name).write_bytes(data)


def test_index_of_another_computer() -> None:  # T-541
    """A cloud folder brings the other computer's index file along with, before or after
    its ledger, for a project at the same path: its rows count only for the lines that
    are in this ledger too."""
    def task(n: int, eid: str, title: str) -> dict[str, object]:
        return add(n, eid, "task", title, "open")

    with repo_dir() as repo:
        fixture(repo)
        base: dict[str, bytes] = ledger_lines.files(repo)
        db: Path = rkindex.index_dir(repo) / rkindex.INDEX_FILE
        for theirs in (
            [],  # older: all of it stands in this ledger
            [task(20, "T-9", "written there")],  # ends at a line end here
            [task(20 + k, f"T-{9 + k}", f"there {k}") for k in range(9)],
        ):
            put_back(repo, base)
            if theirs:
                put(repo, theirs)
            reading_mod.open_index(repo).close()
            index: bytes = db.read_bytes()
            put_back(repo, base)
            put(repo, [task(20, "T-9", "written here!"), task(21, "T-20", "more")])
            reading_mod.open_index(repo).close()  # the index of this computer
            db.write_bytes(index)
            con: sqlite3.Connection = rkindex.open_file(repo)
            try:
                assert reading_mod.sync(con, repo) == "part", theirs
                assert dump(con) == fresh_dump(repo), theirs
                got: dict[str, object] | None = transform_mod.entry(con, "T-9")
                assert got is not None and got["title"] == "written here!", got
            finally:
                con.close()


def _another_rk(repo: Path, fills: bool) -> None:
    """An rk with another SCHEMA opens the same index file: it empties the tables, and
    when it `fills` them its rows say something else."""
    with mock.patch.object(rkindex, "SCHEMA", rkindex.SCHEMA - 1):
        con: sqlite3.Connection = rkindex.open_file(repo)
        try:
            if fills:
                reading_mod.sync(con, repo)
                con.execute("UPDATE entries SET title = 'read in another way'")
        finally:
            con.close()


def test_another_rk_at_the_same_index() -> None:  # DB-421
    """Two versions of rk use one index file, each with tables of its own: whoever has
    opened it, or is just opening it, still gets every entry as the ledger has it."""
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        for fills in (False, True):
            con: sqlite3.Connection = reading_mod.open_index(repo)
            try:
                _another_rk(repo, fills)  # after the door, before the first read
                assert dump(con) == want, fills
            finally:
                con.close()
        real: Callable[..., str] = current_mod.sync_held
        for early, fills in itertools.product((True, False), repeat=2):
            others: list[bool] = [fills]

            def between(*args: Any, **kwargs: Any) -> str:
                """The other rk comes right before or right after the sync."""
                if early and others:
                    _another_rk(repo, others.pop())
                said: str = real(*args, **kwargs)
                if others:
                    _another_rk(repo, others.pop())
                return said

            reading_mod.open_index(repo).close()  # ours again
            with mock.patch.object(current_mod, "sync_held", between):
                con = reading_mod.open_index(repo)
            try:
                assert not others and dump(con) == want, (early, fills)
            finally:
                con.close()


def test_no_rows_into_the_tables_of_another_rk() -> None:
    """Another rk has made the tables its own since this one opened the file: this one
    writes nothing into them."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = rkindex.open_file(repo)
        try:
            _another_rk(repo, True)
            put(repo, [add(20, "T-9", "task", "one more", "open")])
            _another_rk(repo, True)  # the write made them ours again
            theirs: dict[str, list[tuple[object, ...]]] = dump(con)
            for write in (reading_mod.sync, current_mod.rebuild):
                try:
                    write(con, repo)
                except sqlite3.OperationalError as e:
                    assert "another version of rk" in str(e), e
                else:
                    raise AssertionError(f"{write.__name__} wrote")
                assert dump(con) == theirs, write.__name__
        finally:
            con.close()


def test_a_line_that_was_not_taken_in_is_not_gone() -> None:
    """What the index holds as gone from a second file is taken back for good."""
    copies: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.persistence.importing.copies"
    )
    with repo_dir() as repo:
        fixture(repo)
        reading_mod.open_index(repo).close()
        for left in (1, 0):
            con: sqlite3.Connection = rkindex.open_file(repo)
            try:
                if left:
                    con.execute("INSERT INTO gone VALUES (1, '2026/copy.jsonl', 'T-1')")
                rows: list[Any] = con.execute("SELECT * FROM gone").fetchall()
            finally:
                con.close()
            assert len(rows) == left, rows
            if left:
                copies._not_gone(repo, repo / "pm" / "ledger" / "2026" / "copy.jsonl")


def test_unwritable_dir_uses_memory() -> None:
    """R20: RK_INDEX_DIR that is a file: an in-memory index, same content."""
    with repo_dir() as repo:
        fixture(repo)
        want: dict[str, list[tuple[object, ...]]] = fresh_dump(repo)
        blocker: Path = repo.parent / "not-a-dir"
        blocker.write_text("x")
        os.environ["RK_INDEX_DIR"] = str(blocker)
        con: sqlite3.Connection = reading_mod.open_index(repo)
        try:
            assert db_file(con) == "", db_file(con)
            assert rkindex.is_memory(con)
            assert dump(con) == want
            assert blocker.read_text() == "x"
        finally:
            con.close()


# ---- item 3: terms, ranked search on both backends ---------------------------


@contextlib.contextmanager
def index() -> Iterator[sqlite3.Connection]:
    """The fixture's index, open."""
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = reading_mod.open_index(repo)
        try:
            yield con
        finally:
            con.close()


def near(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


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
        os.environ["RK_INDEX_FTS"] = "0"  # an SQLite without FTS5
        try:
            assert ids(search_query.search(con, "splitting the ledgers")) == ids(hits)
        finally:
            del os.environ["RK_INDEX_FTS"]
    with repo_dir() as repo:  # the user's words of a decision are found
        put(repo, [add(
            20, "D-1", "decision", "one more ruling", "done", stage="",
            because="the harbour is closed", rejected="a ferry",
        )])
        with contextlib.closing(reading_mod.open_index(repo)) as con:
            for word in ("harbour", "ferry"):
                assert ids(search_query.search(con, word)) == ["D-1"], word


# ---- item 4: file and related lookups, session reads -------------------------


def says(con: sqlite3.Connection) -> set[tuple[object, ...]]:
    return {
        tuple(r)
        for r in con.execute(
            "SELECT src, dst FROM links WHERE kind = 'says-replaces'"
        )
    }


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
        con: sqlite3.Connection = reading_mod.open_index(repo)
        con.commit()  # not one view: this one has to see what comes later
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
            assert reading_mod.sync(con, repo) == "fresh"  # the write did it
            assert search_query.chains(con) == [
                ("D-20", "D-32"), ("D-21", "D-32"), ("D-22", "D-32")
            ]
            assert dump(con) == fresh_dump(repo)
            put(repo, [  # the lead settles two of them
                ev(41, "set", "D-20", {"status": "superseded"}),
                ev(42, "set", "D-21", {"status": "superseded"}),
            ])
            assert reading_mod.sync(con, repo) == "fresh"  # the write did it
            assert search_query.chains(con) == [("D-22", "D-32")]
            assert dump(con) == fresh_dump(repo)
        finally:
            con.close()


# ---- item 5: shown, the cheap fresh path, locks, concurrent sessions ----------


def test_shown_survives_rebuild() -> None:
    with repo_dir() as repo:
        fixture(repo)
        con: sqlite3.Connection = reading_mod.open_index(repo)
        try:
            keys: list[str] = ["e:D-2", "e:D-4", "f:src/a.py"]
            assert hook_texts_mod.shown(con, S1, keys) == set()
            hook_texts_mod.mark_shown(con, S1, ["e:D-2", "f:src/a.py"])
            hook_texts_mod.mark_shown(con, S1, ["e:D-2"])  # again: no error, one row
            hook_texts_mod.mark_shown(con, S2, ["e:D-4", "focus", "q:0a1b2c3d4e5f"])
            assert hook_texts_mod.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            assert hook_texts_mod.shown(
                con, S2, keys + ["focus", "q:0a1b2c3d4e5f"]
            ) == {"e:D-4", "focus", "q:0a1b2c3d4e5f"}
            assert hook_texts_mod.shown(con, S1, []) == set()
            old: str = "2020-01-01T00:00:00+00:00"
            con.execute("INSERT INTO shown VALUES ('sess-old', 'e:D-1', ?)", (old,))
            current_mod.rebuild(con, repo)
            assert hook_texts_mod.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            assert (
                hook_texts_mod.shown(con, "sess-old", ["e:D-1"]) == set()
            )  # > 30 days
            put(repo, [add(20, "D-6", "decision", "one more ruling", "done")])
            assert reading_mod.sync(con, repo) == "fresh"  # the write did it
            assert hook_texts_mod.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            con.execute("PRAGMA user_version = 99")  # an index of another schema
        finally:
            con.close()
        con = reading_mod.open_index(repo)
        try:
            assert con.execute("PRAGMA user_version").fetchone()[0] == rkindex.SCHEMA
            assert dump(con) == fresh_dump(repo)
            assert hook_texts_mod.shown(con, S1, keys) == {"e:D-2", "f:src/a.py"}
            hook_texts_mod.forget_shown(con, S1)
            assert hook_texts_mod.shown(con, S1, keys) == set()
            assert hook_texts_mod.shown(con, S2, keys) == {"e:D-4"}
        finally:
            con.close()
        os.environ["RK_INDEX_DIR"] = str(repo / "pm" / "ledger.jsonl")  # a file
        con = reading_mod.open_index(repo)
        try:  # in memory: works for the life of the connection
            assert rkindex.is_memory(con)
            hook_texts_mod.mark_shown(con, S1, ["e:D-2"])
            assert hook_texts_mod.shown(con, S1, keys) == {"e:D-2"}
        finally:
            con.close()


# ---- entries one by one: persistence/sqlite/book.py ----------------------------------------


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
    eid: str = naming_mod.next_id(dict(state), prefix)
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
    """A line that changes an entry or claims a stage."""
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
    return _later(n, "set", eid, f)


def _put_piece(rng: random.Random, repo: Path, n: int) -> None:
    """One more line, not by this rk: mostly at the end of its file, else where git may
    put it, late by its time, or a second time."""
    state: Any = reading_mod.load(repo)
    make: Callable[..., dict[str, object]] = rng.choice([_new_entry, _change])
    late: int = rng.randint(1, 30) if rng.random() < 0.15 else 0
    line: dict[str, object] = make(rng, state, max(0, n - late))
    eid: str = str(line["id"])
    uid: str = (
        model_change.line_key(line) if line["ev"] == "add" else state.uid(eid)
    )
    text: str = json.dumps({**line, "ids": {eid: uid}})
    if rng.random() < 0.05:
        text = rng.choice(ledger_lines.read(repo))
    ledger_lines.append(repo, text)
    if rng.random() < 0.15:
        name: str = next(
            x for x, data in ledger_lines.files(repo).items()
            if text in data.decode("utf-8").splitlines()
        )
        head, *lines = (repo / name).read_text().splitlines()
        lines.remove(text)
        lines.insert(rng.randint(0, len(lines)), text)
        (repo / name).write_text("\n".join([head, *lines, ""]))


def _same_as_the_fold(repo: Path) -> None:
    """What `load` gives is a Book, and it says of every entry, in the same order, and
    to each question of core/entry.py, what the folded lines say."""
    all_at_once: Any = reading_mod.load(repo)
    one_by_one: Any = reading_mod.load(repo)
    want: dict[str, Any] = dict(fold_mod.fold(reading_mod.read_events(repo)))
    assert isinstance(one_by_one, ledger_book.Book), type(one_by_one)
    assert list(all_at_once.items()) == list(want.items())
    # the order of the keys too: rk list --json prints them as they come
    assert [str(x) for x in all_at_once.values()] == [str(x) for x in want.values()]
    assert (list(one_by_one), len(one_by_one)) == (list(want), len(want))
    assert all(one_by_one[x] == want[x] for x in reversed(want))
    for prefix in ("T", "D", "DB", "S", "X"):
        assert naming_mod.next_id(one_by_one, prefix) == naming_mod.next_id(
            want, prefix
        ), prefix
    for sid in (S1, S2, ""):
        assert stage_mod.claimed_stage(one_by_one, sid) == stage_mod.claimed_stage(
            want, sid
        )
    assert stage_mod._max_nn(one_by_one) == stage_mod._max_nn(want)
    names: set[str] = {str(x.extra.get("legacy_id", "")) for x in want.values()}
    for x in want.values():
        names |= {x.title, x.title.split("-")[0]}
    for name in names:
        got: list[Any] = naming_mod.matches(one_by_one, name)
        assert got == naming_mod.matches(want, name), name
    in_force: list[str] = [
        x.id for x in want.values() if (x.type, x.status) == ("decision", "done")
    ]
    last: Any = ledger_book.some(one_by_one, ledger_book.LAST_DECISIONS)
    assert list(last) == in_force[-5:]
    for eid in want:
        assert one_by_one.id_of(one_by_one.uid(eid)) == eid


def test_a_book_equals_the_fold() -> None:
    """After a build and after each of 40 random pieces of a ledger, with double numbers
    and lines of rk 0.3.9 between them."""
    how: set[str] = set()
    for seed in range(3):
        rng: random.Random = random.Random(seed)
        with repo_dir() as repo:
            fixture(repo)
            _same_as_the_fold(repo)
            repair_mod.REPAIRS.start()
            try:
                for n in range(1, 41):
                    _put_piece(rng, repo, n)
                    con: sqlite3.Connection = rkindex.open_file(repo)
                    how.add(reading_mod.sync(con, repo))
                    con.close()
                    _same_as_the_fold(repo)
            finally:
                repair_mod.REPAIRS.stop()
                said: list[str] = repair_mod.REPAIRS.take()
            assert said, "no number was double"
    assert {"tail", "part"} <= how, how
    with repo_dir() as repo:
        fixture(repo)
        with opened_book(repo) as state:
            now: Any = ledger_book.layer(state)
            now["T-7"] = dataclasses.replace(state["T-1"], id="T-7")
            assert list(now) == [*state, "T-7"] and len(now) == len(state) + 1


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


def writing_events(closed: int) -> list[dict[str, object]]:
    """`daily_events` with something for each writing command to work on."""
    return [
        *daily_events(closed),
        add(60, "T-3001", "task", "staged work", "staged", links=["DB-2"],
            desc="Work that waits to land."),
        add(61, "T-3002", "task", "going on", "running"),
        add(62, "T-3003", "task", "labelled", "open", legacy_id="L/1"),
        add(63, "S-3", "stage", "gamma", "planned", stage="", queue="2"),
        add(64, "S-4", "stage", "delta", "planned", stage="", queue="3"),
        add(65, "D-8", "decision", "a plain remark", "done"),
    ]


def in_weeks(events: list[dict[str, object]]) -> Iterator[str]:
    """Lines of the old form as weekly files have them: each says its entry's fixed id."""
    model_change: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.change"
    )
    model_entry: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.entry"
    )
    change_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.change"
    )
    errors_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.errors"
    )
    fold_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.entry_types.fold"
    )
    naming_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.entry_types.naming"
    )
    place_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.project.place"
    )
    stage_mod: ModuleType = importlib.import_module(
        "research_kit.scripts.ledger.core.entry_types.stage"
    )
    uids: dict[object, str] = {}
    for line in events:
        uid: str = uids.setdefault(line["id"], model_change.line_key(line))  # of the add
        yield json.dumps({**line, "ids": {line["id"]: uid}})


def test_a_write_in_weekly_files_fetches_no_finished_entries() -> None:
    """What these calls read out of the index does not grow with the closed entries."""
    calls: tuple[tuple[str, ...], ...] = (
        ("token", "--stages"),
        ("set", "S-3", "--before", "S-2"),
        ("set", "S-4", "--status", "dropped", "--note", "not needed"),
        ("set", "D-8", "--type", "event"),
        ("close", "T-3", "--checked", "ran it", "--note", "done",
         "--desc", "The leak is stopped."),
        ("land", "--note", "merged"),
        ("stage-unclaim", "S-1", "--note", "done for today"),
        ("brief-check", "brief.txt"),
    )
    counts: list[list[int]] = []
    for closed in (0, 1800):
        with repo_dir() as repo:
            ledger_lines.write(repo, in_weeks(writing_events(closed)), WEEKLY)
            brief: Path = repo / "brief.txt"
            brief.write_text("DELIVERABLE: x\nTASK: L/1\n", encoding="utf-8")
            reading_mod.load(repo)
            counts.append([
                ledger_lines.fetched(
                    repo, *(str(brief) if x == "brief.txt" else x for x in c)
                )
                for c in calls
            ])
    assert counts[0] == counts[1], dict(zip(calls, zip(*counts)))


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
        con: sqlite3.Connection = reading_mod.open_index(repo)
        try:
            search_query.search(con, "splitting the ledgers of the plan")
            search_query.about_file(con, "src/a.py")
            search_query.suspects(con)
            search_query.session_events(con, f"w{k}")
            hook_texts_mod.mark_shown(con, f"w{k}", [f"e:T-{i}"])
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
            before: dict[str, bytes] = ledger_lines.files(repo)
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
            assert ledger_lines.files(repo) == before
            return []

        try:
            writing_mod.append(repo, while_locked)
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
        con: sqlite3.Connection = reading_mod.open_index(repo)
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
