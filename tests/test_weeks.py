#!/usr/bin/env python3
"""Tests for a ledger kept as one file per week: how it is read and written
(persistence/sqlite/update.py, persistence/sqlite/book.py).
Run: python3 -I test_weeks.py (PASS/FAIL per test)."""

from __future__ import annotations

import concurrent.futures
import contextlib
import io
import itertools
import json
import os
import random
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops it
import ledger_lines  # noqa: E402
import test_story  # noqa: E402

from research_kit.scripts import agents, hook, ledger
from research_kit.scripts import rk as rk_pkg
from research_kit.scripts.ledger import (
    core,
    git,
    persistence,
    reports,
    search,
    trace,
    viewer,
)
from research_kit.scripts.ledger import (
    project as project_pkg,
)
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.operations import stages
from research_kit.scripts.ledger.persistence import importing, jsonl, sqlite
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

_NET: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = str(Path(_NET.name) / "cache")
os.environ.pop("RK_INDEX_DIR", None)
os.environ.pop("RK_INDEX_FTS", None)

PROJECT: str = "2759968089795531"
START: datetime = datetime.fromisoformat("2026-12-26T09:00:00+01:00")
WORDS: tuple[str, ...] = ("alpha", "beta", "gamma", "delta")
Rows = dict[str, list[tuple[object, ...]]]
Line = dict[str, object]
# the rows of the weekly tables, a file by its name: its number goes by its arrival
BY_NAME: dict[str, str] = {
    "parts": "SELECT name, size, indexed, guard, lines, why, counts FROM parts",
    "places": "SELECT name, no, off, len, hash FROM places JOIN parts USING (part)",
    "bad": "SELECT name, no, bad.why, ids FROM bad JOIN parts USING (part)",
}


# ---- helpers ------------------------------------------------------------------------


@contextlib.contextmanager
def project(lines: list[str] | None = None) -> Iterator[Path]:
    """A project with weekly files that hold `lines`, and its own index."""
    with tempfile.TemporaryDirectory() as d:
        repo: Path = Path(d).resolve() / "repo"
        ledger_lines.write(repo, lines or [], PROJECT)
        yield repo


def fold_old(raw: bytes) -> dict[str, Line]:
    """The entries of a ledger in one file, by the reader of that form, without the
    numbers of their lines."""
    return {
        i: plain(e)
        for i, e in entry_types.fold.fold(
            v0_3_9_to_v0_3_10.old_ledger.parse(raw)
        ).items()
    }


def plain(e: core.entry.Entry) -> Line:
    """An entry without the numbers of its lines."""
    return {k: v for k, v in vars(e).items() if k != "lines"}


def in_index(con: sqlite3.Connection) -> dict[str, Line]:
    """The entries that an index holds, as `fold_old` gives them."""
    return {
        r["id"]: plain(core.entry.Entry(**json.loads(r["json"])))
        for r in con.execute("SELECT id, json FROM entries")
    }


def entries(repo: Path) -> dict[str, Line]:
    """The entries of `repo` as a command gets them."""
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        return in_index(con)


def words(con: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Every word of the full-text table with its place."""
    if sqlite.database.backend(con) != "fts5":
        return []
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS temp.words "
        "USING fts5vocab(main, fts, instance)"
    )
    return sorted(tuple(r) for r in con.execute("SELECT * FROM temp.words"))


def rows(con: sqlite3.Connection) -> Rows:
    """All that an index says of the ledger, but for the lines that are gone."""
    tables: dict[str, str] = {
        **{t: f"SELECT * FROM {t}" for t in sqlite.database.DERIVED}, **BY_NAME,
    }
    out: Rows = {
        t: sorted(tuple(r) for r in con.execute(q)) for t, q in tables.items()
    }
    return {**out, "words": words(con)}


def anew(repo: Path) -> Rows:
    """The rows of an index that is built from the files as they are."""
    with tempfile.TemporaryDirectory() as d:
        with mock.patch.dict(os.environ, {"RK_INDEX_DIR": d}):
            with contextlib.closing(persistence.reading.open_index(repo)) as con:
                return rows(con)


def same(repo: Path, con: sqlite3.Connection, where: object) -> None:
    """The index `con`, which grew, holds what one built anew holds (R6), and its
    entries are what all lines give that are read at once."""
    grown, new = rows(con), anew(repo)
    grown["entries"], new["entries"] = (
        [(*x[:-5], json.loads(str(x[-5])), *x[-4:]) for x in rows_["entries"]]
        for rows_ in (grown, new)
    )
    for table in new:
        assert grown[table] == new[table], (where, table, "grown is not as anew")
    lines: core.entry.State = entry_types.fold.fold(sqlite.lines.all_lines(con, repo))
    assert in_index(con) == {i: plain(e) for i, e in lines.items()}, where


# ---- any order of arrival -----------------------------------------------------------


class World:
    """Lines that several computers could have written: many in one second, numbers used
    twice, entries that move twice, clocks that are behind."""

    def __init__(self, rng: random.Random) -> None:
        """No line yet."""
        self.rng: random.Random = rng
        self.uids: dict[str, str] = {}  # entry -> a number that it had
        self.top: dict[str, int] = {"T": 3, "S": 1, "D": 2}

    def ts(self) -> str:
        """One of few seconds in three weeks, in two time zones."""
        at: datetime = START + timedelta(
            days=self.rng.choice((0, 0, 1, 2, 9, 16)), seconds=self.rng.randrange(4)
        )
        if self.rng.random() < 0.2:
            far: str = "2026-01-01T00:00:00-11:00"
            at = at.astimezone(datetime.fromisoformat(far).tzinfo)
        return at.isoformat()

    def made(
        self, ev: str, uid: str, f: Line, ids: dict[str, str] | None = None,
        **more: object,
    ) -> str:
        """A line about the entry `uid` as rk writes it."""
        eid: str = self.uids[uid]
        return jsonl.line.summed({
            "ts": self.ts(), "who": "lead", "ev": ev, "id": eid, "f": f,
            "kit": "0.3.10", **more, "ids": {**(ids or {}), eid: uid},
        }).decode("ascii")

    def add(self) -> str:
        """A new entry, often with a number that another one has."""
        rng: random.Random = self.rng
        p: str = rng.choice("TTTSD")
        self.top[p] += rng.random() < 0.6
        uid: str = f"{rng.getrandbits(64):016x}"
        number: int = rng.randint(max(1, self.top[p] - 2), self.top[p])
        self.uids[uid] = f"{p}-{number}"
        kind: str = {"T": "task", "S": "stage", "D": "decision"}[p]
        return self.made("add", uid, {
            "type": kind, "title": " ".join(rng.choices(WORDS, k=4)),
            "status": "done" if p == "D" else "open",
        })

    def line(self) -> str:
        """One more line."""
        rng: random.Random = self.rng
        if not self.uids or rng.random() < 0.25:
            return self.add()
        uid: str = rng.choice(list(self.uids))
        said: str = " ".join(rng.choices(WORDS, k=4))
        what: str = rng.choices(("claim", "renumber", "more", "set"), (3, 3, 3, 8))[0]
        stages: list[str] = [u for u, i in self.uids.items() if i[0] == "S"]
        if what == "claim" and stages:
            who: Line = {"session": rng.choice(("one", "two", ""))}
            return self.made("claim", rng.choice(stages), who)
        if what == "renumber":
            return self.renumber(uid)
        if what == "more":
            return self.made("set", uid, {}, more={"note": f" {said}"})
        f: Line = {"note": said}
        if rng.random() < 0.3 and self.uids[uid][0] != "D":
            f["status"] = rng.choice(("open", "running", "done"))
        other: str = rng.choice(list(self.uids))
        if self.uids[other] == self.uids[uid] or rng.random() < 0.5:
            return self.made("set", uid, f)
        link: str = self.uids[other]
        return self.made("set", uid, {**f, "links": [link]}, {link: other})

    def renumber(self, uid: str) -> str:
        """Another number for the entry; sometimes two computers each give it one."""
        p: str = self.uids[uid][0]
        self.top[p] += 1 + self.rng.randint(0, 1)
        to: str = f"{p}-{self.top[p]}"
        line: str = self.made("renumber", uid, {"to": to}, {to: uid})
        if self.rng.random() < 0.6:
            self.uids[uid] = to
        return line


class Files:
    """The weekly files of a project, and what git, a sync service, a power cut and a
    person do to them."""

    def __init__(self, repo: Path, rng: random.Random) -> None:
        """No file yet."""
        self.folder: Path = repo / ledger.constants.DIR_REL
        self.repo: Path = repo
        self.rng: random.Random = rng
        self.world: World = World(rng)
        self.past: list[tuple[Path, bytes]] = []
        self.clock: int = 10**18

    def put(self, path: Path, data: bytes | None) -> None:
        """Another file in its place, with another time; None takes it away."""
        if path.exists():
            self.past.append((path, path.read_bytes()))
        if data is None:
            path.unlink()
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.clock += 10**6
        os.utime(path, ns=(self.clock, self.clock))

    def write(self, line: str) -> None:
        """As rk writes, without a lock."""
        name: str = jsonl.weekly.week_name(str(json.loads(line)["ts"]))
        path: Path = self.folder / name
        data: bytes = path.read_bytes() if path.exists() else b""
        if data and not data.endswith(b"\n"):
            data += b"\n"
        if PROJECT not in jsonl.weekly.projects(data):
            data += jsonl.weekly.head(PROJECT, name)
        self.put(path, data + line.encode("ascii") + b"\n")

    def one(self) -> str:
        """One change; what it was."""
        found: list[Path] = sorted(self.folder.rglob("*.jsonl"))
        if not found or self.rng.random() < 0.3:
            for _ in range(self.rng.randint(1, 4)):
                self.write(self.world.line())
            return "write"
        path: Path = self.rng.choice(found)
        what: str = self.rng.choice((*SPOILED, "merge", "copy", "goes", "older"))
        data: bytes = path.read_bytes()
        if what == "merge":  # the lines of another computer, before the own ones
            self.put(path, self._merged(path, data))
        elif what == "copy":
            other: str = f"{path.stem} (copy {self.rng.randint(1, 3)}).jsonl"
            self.put(path.with_name(other), self._merged(path, data))
        elif what == "goes":
            if len(found) > 1:  # a marker without a file is refused (test_moving.py)
                self.put(path, None)
        elif what == "older":
            self.put(*self.rng.choice(self.past or [(path, data)]))
        else:
            self.put(path, SPOILED[what](self.rng, data))
        return what

    def _merged(self, path: Path, data: bytes) -> bytes:
        """`data` with some new lines of the same week among its own."""
        own: list[bytes] = data.split(b"\n")
        new: list[str] = [self.world.line() for _ in range(6)]
        at: int = self.rng.randint(1, max(1, len(own) - 1))
        return b"\n".join([*own[:at], *(
            x.encode("ascii") for x in new
            if jsonl.weekly.week_name(str(json.loads(x)["ts"]))[:-6] in path.as_posix()
        ), *own[at:]])

    def repair(self, twice: dict[str, list[str]]) -> None:
        """Gives each entry a number of its own; the first one keeps it."""
        for eid, uids in twice.items():
            for uid in uids[1:]:
                self.world.uids[uid] = eid
                self.write(self.world.renumber(uid))


def _swapped(rng: random.Random, data: bytes) -> bytes:
    """The two halves of the lines, the later one first."""
    own: list[bytes] = data.split(b"\n")
    at: int = rng.randint(1, max(1, len(own) - 1))
    return b"\n".join([own[0], *own[at:-1], *own[1:at], b""])


# what spoils a file or changes it inside
SPOILED: dict[str, Callable[[random.Random, bytes], bytes]] = {
    "swapped": _swapped,
    "cut": lambda rng, x: x[: -rng.randint(1, min(60, len(x) - 1))],
    "windows": lambda rng, x: x.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"),
    "no end": lambda rng, x: x.rstrip(b"\r\n"),
    "twice": lambda rng, x: x + b"\n" + rng.choice(x.split(b"\n")) + b"\n",
    "by hand": lambda rng, x: x.replace(b"alpha", b"beta ", rng.randint(1, 3)),
    "first line": lambda rng, x: b"x" + x,
    "bom": lambda rng, x: jsonl.weekly.BOM + x,
}


def life(seed: int, steps: int) -> None:
    """One life of a project, every second one of them with lines from before the move:
    after each change the grown index is the right one."""
    rng: random.Random = random.Random(seed)
    raw, meant = joined(rng) if seed % 2 else (b"", {})
    with project(with_ids(with_on(raw, meant), meant)) as repo:
        files: Files = Files(repo, rng)
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            for r in con.execute("SELECT uid, id, prefix, num FROM entries"):
                files.world.uids[r["uid"]] = r["id"]
                top: dict[str, int] = files.world.top
                top[r["prefix"]] = max(top[r["prefix"]], r["num"])
            con.commit()  # the read ends: from here on this one writes
            for n in range(steps):
                did: str = files.one()
                for _ in range(20):
                    try:
                        persistence.reading.sync(con, repo)
                        break
                    except sqlite.update.Doubles as err:
                        files.repair(err.twice)
                else:
                    raise AssertionError((seed, n, did, "the repair never ends"))
                same(repo, con, (seed, n, did))


def test_any_change_of_the_files() -> None:
    """R3, R6: whatever happens to the files, a line counts once, and the index that
    grew is the one that is built from nothing."""
    for seed in range(1, 7):
        life(seed, 25)


# ---- numbers that two computers used ------------------------------------------------


class Computer:
    """A ledger in the old form, written with the functions of that form."""

    def __init__(self, name: str, rng: random.Random, clock: list[int]) -> None:
        """An empty ledger; `clock` is shared by all computers."""
        self.name: str = name
        self.rng: random.Random = rng
        self.clock: list[int] = clock
        self.raw: bytes = b""

    def tick(self, new: list[Line], steps: tuple[int, ...]) -> None:
        """Gives the lines `new` their times."""
        for ev in new:
            self.clock[0] += self.rng.choice(steps)
            ev["ts"] = (START + timedelta(seconds=self.clock[0])).isoformat()

    def write(self, ev: str, eid: str, f: Line, meant: dict[tuple[str, str], str],
              says_on: bool) -> None:
        """One more line; `meant` learns which entry each number in it means."""
        read: list[core.change.Line] = jsonl.line.numbered_lines(self.raw)
        now: list[core.change.Line] = git.old_numbers.renumbered(read)
        adds: dict[str, Line] = {
            str(x["id"]): raw for (_, raw), (_, x) in zip(read, now) if x["ev"] == "add"
        }
        line: Line = {
            "ts": "", "who": "lead", "ev": ev, "id": eid, "f": f, "kit": "0.3.9",
            "sid": self.name,
        }
        self.tick([line], (1, 1, 30_000))
        if ev == "add":
            adds[eid] = line
        if says_on:
            on: dict[str, str] = {
                x: core.change.entry_key(adds[x]) for x in core.numbers.named_ids(line)
                if (ev, eid) != ("add", x)
            }
            line = {**line, "on": on} if on else line
        for x in core.numbers.named_ids(line):
            meant[core.change.line_key(line), x] = core.change.line_key(adds[x])
        self.raw += json.dumps(line).encode("ascii") + b"\n"

    def work(self, meant: dict[tuple[str, str], str], says_on: bool) -> None:
        """A new entry, or a change of one with links to others."""
        state: core.entry.State = entry_types.fold.fold(
            v0_3_9_to_v0_3_10.old_ledger.parse(self.raw)
        )
        rng: random.Random = self.rng
        said: str = f"{self.name} {' '.join(rng.choices(WORDS, k=3))}"
        if not state or rng.random() < 0.45:
            p, kind = rng.choice((("T", "task"), ("T", "task"), ("S", "stage")))
            new: Line = {"type": kind, "title": said, "status": "open"}
            self.write("add", entry_types.naming.next_id(state, p), new, meant, says_on)
            return
        eid: str = rng.choice(list(state))
        if state[eid].type == "stage" and rng.random() < 0.5:
            f: Line = {"session": rng.choice(("one", "two"))}
            self.write("claim", eid, f, meant, says_on)
            return
        links: list[str] = rng.sample(list(state), k=min(2, len(state)))
        self.write("set", eid, {"note": said, "links": links}, meant, says_on)

    def pull(self, other: Computer) -> None:
        """git's union merge: the new lines of both sides, in one of the two orders."""
        a, b = self.raw.split(b"\n")[:-1], other.raw.split(b"\n")[:-1]
        both: list[bytes] = [x for x in a if x in b]
        sides: list[list[bytes]] = [[x for x in s if x not in both] for s in (a, b)]
        self.rng.shuffle(sides)
        self.raw = b"".join(x + b"\n" for x in [*both, *sides[0], *sides[1]])

    def repair(self) -> None:
        """Gives each entry a number of its own, as rk does before a command."""
        while new := v0_3_9_to_v0_3_10.old_ledger.repair_lines(
            jsonl.line.numbered_lines(self.raw), "rk"
        )[0]:
            self.tick(new, (1,))
            self.raw += b"".join(json.dumps(x).encode("ascii") + b"\n" for x in new)


def joined(rng: random.Random) -> tuple[bytes, dict[tuple[str, str], str]]:
    """A ledger that two or three computers wrote, joined and repaired by themselves;
    (line, number in it) -> the entry that the writer meant."""
    meant: dict[tuple[str, str], str] = {}
    clock: list[int] = [0]
    says_on: bool = rng.random() < 0.6  # rk before 0.3.7 did not
    pcs: list[Computer] = [Computer(x, rng, clock) for x in "abc"[:rng.choice((2, 3))]]
    pcs[0].work(meant, True)
    for x in pcs[1:]:
        x.raw = pcs[0].raw
    for _ in range(rng.randint(3, 6)):
        for x in pcs:
            for _ in range(rng.randint(0, 4)):
                x.work(meant, says_on)
        a, b = rng.sample(pcs, 2)
        a.pull(b)
        a.repair()
        b.repair()
    for x in pcs[1:]:
        pcs[0].pull(x)
    pcs[0].repair()
    return pcs[0].raw, meant


def with_on(raw: bytes, meant: dict[tuple[str, str], str]) -> bytes:
    """The ledger `raw` with `on` in every line: what its writers meant, for the reader
    of the old form, which else has to guess."""
    out: list[bytes] = []
    for line in raw.split(b"\n")[:-1]:
        ev: Line = json.loads(line)
        on: dict[str, str] = {
            x: meant[core.change.line_key(ev), x][:8]
            for x in core.numbers.named_ids(ev)
            if (core.change.line_key(ev), x) in meant
        }
        out.append(json.dumps({**ev, "on": on}).encode("ascii") + b"\n")
    return b"".join(out)


def with_ids(raw: bytes, meant: dict[tuple[str, str], str]) -> list[str]:
    """The lines `raw` with the entry behind each number, as the move writes them."""
    out: list[str] = []
    for line in raw.split(b"\n")[:-1]:
        ev: Line = json.loads(line)
        ids: dict[str, str] = {
            x: meant.get((core.change.line_key(ev), x), "")
            for x in core.numbers.named_ids(ev)
        }
        if ev["ev"] == "renumber":
            ids = {str(ev["id"]): git.old_numbers.move_of(0, ev)[2][0]}
        out.append(v0_3_9_to_v0_3_10.old_ledger.with_ids(line, ids).decode("ascii"))
    return out


def test_numbers_used_twice() -> None:
    """R4: the entries and their numbers are those that rk migrate reads, in whatever
    order the lines arrive, a few at a time, with and without `on` in them."""
    twice: int = 0
    for seed in range(1, 41):
        rng: random.Random = random.Random(seed)
        raw, meant = joined(rng)
        lines: list[str] = with_ids(raw, meant)
        left: list[str] = rng.sample(lines, k=len(lines))
        with (
            project() as repo,
            contextlib.closing(sqlite.database.open_file(repo)) as con,
        ):
            while left:
                ledger_lines.append(repo, *left[:5])
                left = left[5:]
                try:
                    persistence.reading.sync(con, repo)
                except sqlite.update.Doubles:  # the line that settles it is on its way
                    twice += 1
            got: dict[str, Line] = in_index(con)
            assert got == fold_old(with_on(raw, meant)), seed
            moved: sqlite.lines.Moves = sqlite.lines.moved(con)
            assert len(moved) == len({
                git.old_numbers.move_of(0, ev)[2][0] for x in raw.split(b"\n")[:-1]
                if (ev := json.loads(x))["ev"] == "renumber"
            }), seed
    assert twice > 20, twice
    both: list[str] = [
        jsonl.line.summed({
            "ts": f"2026-12-22T10:00:0{k}+01:00", "who": "lead", "ev": ev, "f": f,
            "id": "T-1", "ids": {x: uid * 16 for x in ("T-1", f.get("to", "T-1"))},
        }).decode("ascii")
        for k, (ev, uid, f) in enumerate((
            ("add", "a", {"type": "task", "title": "a", "status": "open"}),
            ("add", "b", {"type": "task", "title": "b", "status": "open"}),
            ("renumber", "b", {"to": "T-2"}),
            ("renumber", "b", {"to": "T-3"}),
            ("set", "b", {"note": "work"}),
        ))
    ]
    with project(both) as repo:
        state: dict[str, Line] = entries(repo)
        assert {i: e["title"] for i, e in state.items()} == {"T-1": "a", "T-2": "b"}
        assert state["T-2"]["note"] == "work" and not state["T-1"].get("note"), state


# ---- single rules -------------------------------------------------------------------


def old_lines(*made: str) -> list[str]:
    """Lines of the old form with their ids, where no number was used twice."""
    adds: dict[str, str] = {
        str(ev["id"]): core.change.line_key(ev)
        for x in made if (ev := json.loads(x))["ev"] == "add"
    }
    return [
        v0_3_9_to_v0_3_10.old_ledger.with_ids(x.encode("utf-8"), {
            i: adds[i] for i in core.numbers.named_ids(json.loads(x)) if i in adds
        }).decode("utf-8") for x in made
    ]


def sample() -> list[str]:
    """The made-up project of test_story in weekly files."""
    return old_lines(*test_story.ledger_lines())


def test_lines_before_the_add_of_their_entry() -> None:
    """The change came with a sync, its add has not: the line waits, and a second add of
    one entry has no effect."""
    first, change = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.ev("2026-12-28T10:00", "set", "T-1", note="n"),
    )
    again: Line = {**json.loads(first), "ts": "2026-12-30T10:00:00+01:00"}
    with (
        project([change]) as repo,
        contextlib.closing(persistence.reading.open_index(repo)) as con,
    ):
        assert in_index(con) == {} and not sqlite.lines.all_lines(con, repo)
        con.commit()  # the read ends: from here on this one writes
        ledger_lines.append(repo, first, json.dumps(again))
        assert persistence.reading.sync(con, repo) == "part"
        assert in_index(con)["T-1"]["note"] == "n"
        same(repo, con, "late add")


def test_a_line_names_the_last_one_that_its_writer_knew() -> None:
    """`seen` is the sum of the line that counted last for the entry, not of the last
    one in the file; of an old one the sum that it would have. So two computers write
    two lines for one command when only one of them had what a third one wrote. A line
    with a `seen` that no line has counts like any other."""
    def last(repo: Path) -> Line:
        """The line that the last command wrote."""
        return json.loads(ledger_lines.read(repo)[-1])

    old: str = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", "")
    )[0]
    with project([old]) as repo:
        rk_said(repo, "set", "T-1", "--owner", "ann")
        first: Line = last(repo)
        fits: bytes = jsonl.line.summed(json.loads(old))
        assert str(first["seen"]).encode() == fits[-10:-2], first
        assert [*first][-2:] == ["seen", "sum"], first
        third: Path = Path(shutil.copytree(repo, repo.parent / "third"))
        rk_said(third, "set", "T-1", "--note", "by a third one")
        knew: Path = Path(shutil.copytree(third, repo.parent / "knew"))
        for x in (repo, knew):
            rk_said(x, "set", "T-1", "--desc", "d")
        assert last(repo)["seen"] == first["sum"], last(repo)
        assert last(knew)["seen"] == last(third)["sum"] != first["sum"], last(knew)
        now: Line = last(repo)
        ledger_lines.append(repo, jsonl.line.summed({  # an older one that comes last
            **first, "ts": "2026-12-21T11:00:00+01:00", "f": {"title": "late"},
            "seen": "00000000",
        }).decode("ascii"))
        assert entries(repo)["T-1"]["title"] == "late"
        persistence.writing.append(repo, lambda state: [
            project_pkg.session.make_event("lead", ev, eid, f) for ev, eid, f in (
                ("set", "T-1", {"desc": "d2"}), ("set", "T-1", {"desc": "d3"}),
                ("add", "T-2", {"type": "task", "title": "u", "status": "open"}),
                ("set", "T-2", {"desc": "d"}),
            )
        ])
        one, two, add, change = map(json.loads, ledger_lines.read(repo)[-4:])
        assert one["seen"] == now["sum"] and two["seen"] == one["sum"], (one, two)
        assert "seen" not in add and change["seen"] == add["sum"], (add, change)


def test_the_same_change_again_in_one_second() -> None:
    """A line of that second in a sync copy counts last, so all three changes name it
    as `seen`: the third is not taken for the first one (D-656)."""
    with project(old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", "")
    )) as repo:
        def change(**f: object) -> None:
            """One change of T-1, always of the same second."""
            persistence.writing.append(repo, lambda state: [{
                **project_pkg.session.make_event("lead", "set", "T-1", f),
                "ts": "2026-12-22T10:00:00+01:00",
            }])

        change(owner="ann")
        week: Path = repo / ledger.constants.DIR_REL / max(jsonl.weekly.stats(repo))
        head, *rest = week.read_bytes().splitlines(keepends=True)
        week.with_name(f"{week.stem} 2.jsonl").write_bytes(
            head + rest[0] * 9 + rest[1]
        )
        week.write_bytes(head + rest[0])
        for note in ("a", "b", "a"):
            change(desc=note)
        assert entries(repo)["T-1"]["desc"] == "a", ledger_lines.read(repo)


def test_a_change_on_a_clock_that_is_behind_counts() -> None:
    """Catches: a new line dated before the last change of its entry, which then does
    not count, so the status never changes (D-656)."""
    ahead: str = (datetime.now().astimezone() + timedelta(minutes=5)).isoformat(
        timespec="seconds"
    )
    with project() as repo:
        log(repo, "t")
        persistence.writing.append(repo, lambda _: [{  # the computer that is ahead
            **project_pkg.session.make_event(
                "lead", "set", "T-1", {"status": "running"}
            ),
            "ts": ahead,
        }])
        rk(repo, "close", "T-1", "--note", "ok", "--checked", "c", "--desc", "d")
        assert entries(repo)["T-1"]["status"] == "done", ledger_lines.read(repo)
        with tempfile.TemporaryDirectory() as d:  # and in an index that is built anew
            with mock.patch.dict(os.environ, {"RK_INDEX_DIR": d}):
                assert entries(repo)["T-1"]["status"] == "done"


def test_a_fixed_id_is_drawn_again_when_it_is_taken() -> None:
    """By an entry that is there, or by another one of the same command."""
    with project(old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", "")
    )) as repo:
        def uids() -> list[str]:
            """The fixed ids of the entries that were added."""
            return [
                sqlite.check.own_uid(json.loads(x)) for x in ledger_lines.read(repo)
            ]

        (uid,) = uids()
        draws: list[str] = [uid, uid, "c" * 16, "c" * 16, uid, "d" * 16]
        with mock.patch.object(
            persistence.writing.secrets, "token_hex", side_effect=draws
        ):
            persistence.writing.append(repo, lambda state: [
                project_pkg.session.make_event("lead", "add", eid, {
                    "type": "task", "title": eid, "status": "open",
                }) for eid in ("T-2", "T-3")
            ])
        assert sorted(uids()) == sorted([uid, "c" * 16, "d" * 16])


def test_two_entries_with_one_fixed_id() -> None:
    """Two copies drew the same id, and git joins them: a command says so once with both
    titles, rk doctor each time, and both lines stay. Silent: the same line in two
    files, and one old line that two computers moved with other ids."""
    said: str = "as one entry"
    old: str = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", "")
    )[0]
    with project([old]) as repo:
        (repo / ".gitattributes").write_text("pm/ledger/**/*.jsonl merge=union\n")
        (repo / ".gitignore").write_text("pm/STATUS.md\npm/.index/\n")
        test_story.git(repo, "init", "-q")
        commit_all(repo)
        test_story.git(repo, "branch", "other")
        for title in ("mine", "theirs"):
            if title == "theirs":
                test_story.git(repo, "checkout", "-q", "other")
            with mock.patch.object(
                persistence.writing.secrets, "token_hex", return_value="e" * 16
            ):
                rk_said(repo, "add", "task", title, "--desc", "d", "--note", title)
            commit_all(repo)
        test_story.git(repo, "merge", "-q", "--no-edit", "-")
        (told,) = [x for x in rk_said(repo, "list").split("\n") if said in x]
        assert '"mine"' in told and '"theirs"' in told, told
        assert said not in rk_said(repo, "list")
        for _ in range(2):
            assert rk_said(repo, "doctor").count(said) == 1
        assert sum("e" * 16 in x for x in ledger_lines.read(repo)) == 2
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            persistence.reading.sync(con, repo)
            same(repo, con, "one id")
    add: Line = json.loads(old)
    ids: dict[str, str] = core.change.line_ids(add)
    moved: list[str] = [
        json.dumps({**add, "ids": {**ids, "D-1": x * 16}}) for x in "ab"
    ]
    with project(moved) as repo:
        week: Path = repo / ledger.constants.DIR_REL / max(jsonl.weekly.stats(repo))
        shutil.copy(week, week.with_name(f"{week.stem} 2.jsonl"))
        assert said not in rk_said(repo, "list") + rk_said(repo, "doctor")


def test_a_change_that_this_rk_cannot_read() -> None:
    """`less` and `more` of a shape or for a field that no rk writes today: the field
    stays as it is, the rest of the line counts, and rk doctor names the line. Of two
    old lines with whole sign-offs the later one counts, as rk 0.3.9 read them."""
    add, change, *signs = old_lines(
        test_story.add("2026-12-21T10:00", "S-1", "stage", "01-t", "open", ""),
        test_story.ev("2026-12-21T10:03", "set", "S-1", desc="since"),
        *(test_story.ev(f"2026-12-21T10:0{n}", "set", "S-1", signed_off=f"D-{n}")
          for n in (1, 2)),
    )
    with project([add]) as repo:
        before: Line = entries(repo)["S-1"]
    for parts, names in (
        ({"more": {"note": 5, "links": {"x": 1}}}, "note, links"),
        ({"more": {"links": "D-1", "queue": ["x"], "status": "x"}}, "links, queue"),
        ({"less": {"note": "n", "refs": None}}, "note, refs"),
        ({"less": ["x"], "more": 7}, "less, more"),
        ({"less": {"note": ["n"]}, "more": {"owner": ["x"]}}, "note, owner"),
        ({"more": {"note": ["a"], "signed_off": "D-3"}}, "note, signed_off"),
        ({"more": {"links": [5], "files": [{"path": "x"}]}}, "links, files"),
    ):
        line: str = json.dumps({**json.loads(change), **parts})
        with project([add, *signs, line]) as repo:
            now: Line = entries(repo)["S-1"]
            assert now == {
                **before, "desc": "since", "updated": now["updated"],
                "extra": {"signed_off": "D-2"},
            }, (parts, now)
            assert names in rk_said(repo, "list")  # any command says it, once
            (said,) = [x for x in rk_said(repo, "doctor").split("\n") if names in x]
            assert "2026/12-W52-ledger.jsonl:5" in said, said


def test_a_line_that_only_a_newer_rk_reads() -> None:
    """This computer has an older rk than the one that wrote the line: a command and
    rk doctor say so, with its place, and call nothing damaged. After the update the
    line counts, though its file is the same. An older rk's line is damaged."""
    add, change = old_lines(  # by kit 0.2.10
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.ev("2026-12-21T10:01", "set", "T-1", note="since"),
    )
    place: str = "2026/12-W52-ledger.jsonl:3"
    shape: Line = {**json.loads(change), "f": {"files": "x"}}  # no list
    for line, old in ((change, {"EVENTS": ("add",)}), (json.dumps(shape), {})):
        with project([add, line]) as repo:
            with mock.patch.object(
                ledger.errors, "kit_version", lambda: "0.2.9"
            ), mock.patch.multiple(
                core.change, **{"EVENTS": core.change.EVENTS, **old}
            ):
                for command in ("list", "doctor"):
                    (said,) = [
                        x for x in rk_said(repo, command).split("\n") if place in x
                    ]
                    assert "update research-kit" in said and "0.2.10" in said, said
                assert entries(repo)["T-1"]["note"] == "n"
            after: str = "\n".join(importing.notices.untold(repo))
            assert "update research-kit" not in after, after
            assert (place in after) != bool(old), after
            assert entries(repo)["T-1"]["note"] == ("since" if old else "n")
    for kit, word in (("99.0.0", "update research-kit"), ("0.2.10", "by hand")):
        claim: str = json.dumps({
            **json.loads(change), "ev": "claim", "f": {}, "kit": kit,
        })
        with tempfile.TemporaryDirectory() as d:
            ledger_lines.write(Path(d), [add, claim])
            said = rk_said(Path(d), "migrate")
            assert word in said, (kit, said)


def test_a_file_that_may_not_be_read() -> None:
    """Every command that needs the file ends in one line with its name and the reason,
    never in a traceback, and does not send the user to look for a new entry."""
    if os.name == "nt" or os.geteuid() == 0:
        print("left out: a file its owner may not read: not on Windows, not as root")
        return
    for indexed, which in ((True, max), (True, min), (False, max), (False, min)):
        with project(three_tasks()) as repo:
            path: Path = (
                repo / ledger.constants.DIR_REL / which(jsonl.weekly.stats(repo))
            )
            if indexed:
                rk_said(repo, "list")
                path.write_bytes(path.read_bytes() + b"\n")  # so that it is read anew
            path.chmod(0)
            try:
                for argv in (
                    ("list",), ("show", "T-1"), ("search", "work"), ("recent",),
                    ("find", "work"), ("inforce",), ("brief",), ("story",),
                    ("trace", "T-1"), ("trail",),
                ):
                    code, out = rk_pkg._inproc([*argv, "--repo", str(repo)], True)
                    assert code == 1 and out.count("\n") == 1, (indexed, argv, out)
                    assert f"{path.name}: Permission denied" in out, (argv, out)
                    assert "rk recent" not in out, (argv, out)
                code, out = rk_pkg._inproc(
                    ["set", "T-1", "--note", "x", "--repo", str(repo)], True
                )
                assert code == 1 and "nothing was written" in out, (indexed, out)
            finally:
                path.chmod(0o644)
    with project(old_lines(*(
        test_story.add(ts, eid, "task", "t", "open", "")
        for ts, eid in (("2026-12-21T10:00", "T-1"), ("2027-01-05T10:00", "T-2"))
    ))) as repo:
        year: Path = repo / ledger.constants.DIR_REL / "2027"
        was: dict[str, bytes] = weeks(repo)
        year.chmod(0)
        try:  # its entries are not gone without a word, nor is a number given again
            for argv in (("list",), ("add", "task", "x", "--desc", "d", "--note", "n")):
                code, out = rk_pkg._inproc([*argv, "--repo", str(repo)], True)
                assert code == 1, (argv, out)
        finally:
            year.chmod(0o755)
        assert weeks(repo) == was


def test_a_bad_line_stops_nothing_else() -> None:
    """R10: a damaged, unfinished, changed, foreign or lost line is named with its file,
    once; everything else counts."""
    names: tuple[str, str] = ("2026/12-W52-ledger.jsonl", "2026/12-W53-ledger.jsonl")
    lines: list[str] = old_lines(*(
        test_story.add(f"2026-12-{day}T10:00", f"T-{n}", "task", f"t{n}", "open", "")
        for n, day in ((1, 21), (2, 28), (3, 29))
    ))
    with project(lines) as repo:
        folder: Path = repo / ledger.constants.DIR_REL
        assert importing.notices.untold(repo) == {}
        good: bytes = (folder / names[0]).read_bytes()
        spoiled: dict[str, tuple[bytes, str]] = {
            "damaged": (good + b'{"ts": 7}\n', f"{names[0]}:3"),
            "unfinished": (good + b'{"ts": "2026-12-2', "not finished"),
            "lost": (jsonl.weekly.head(PROJECT, names[0]), "gone (T-1)"),
            "foreign": (
                jsonl.weekly.head("0" * 16, names[0]) + b"{}\n",
                "another project",
            ),
            "first line": (good[1:], "first line is damaged"),
        }
        for what, (data, word) in spoiled.items():
            (folder / names[0]).write_bytes(data)
            said: dict[str, str] = importing.notices.untold(repo)
            assert any(word in x for x in said), (what, said)
            assert {"T-2", "T-3"} <= set(entries(repo)), what
            assert "T-1" in entries(repo) or what in ("lost", "foreign"), what
            importing.notices.told(repo, list(said.values()))
            assert importing.notices.untold(repo) == {}, what
            (folder / names[0]).write_bytes(good)
            assert set(entries(repo)) == {"T-1", "T-2", "T-3"}, what
        line: bytes = jsonl.line.summed({**json.loads(lines[0]), "id": "T-1"})
        (folder / names[0]).write_bytes(
            jsonl.weekly.head(PROJECT, names[0])
            + line.replace(b'"t1"', b'"by hand"')
            + b"\n"
        )
        assert entries(repo)["T-1"]["title"] == "by hand"
        assert any("somebody changed" in x for x in importing.notices.untold(repo))
    with project(old_lines(*(
        test_story.add(f"2026-03-0{n}T10:00", f"T-{n}", "task", f"t{n}", "open", "")
        for n in (3, 4)
    ))) as repo:  # a sync that keeps size and time swaps two lines of an old week
        rk_said(repo, "list")
        (name,) = weeks(repo)
        path: Path = repo / ledger.constants.DIR_REL / name
        st: os.stat_result = path.stat()
        head, *rows = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(b"".join([head, *rows[::-1]]))
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        for argv in (("set", "T-3", "--note", "n"), ("list",)):
            rk_said(repo, *argv)
        assert {i: e["title"] for i, e in entries(repo).items()} == {
            "T-3": "t3", "T-4": "t4",
        }


def test_no_record_of_a_stage_is_stale() -> None:
    """The records of a closed and of a reopened stage, written before the move, are
    still those of the last close; one written since names a file and a line in it."""
    day: str = "2026-12-21T1"
    made: list[str] = [
        test_story.add(f"{day}0:00", "S-1", "stage", "one", "open", ""),
        test_story.add(f"{day}0:00", "S-2", "stage", "two", "open", ""),
        test_story.ev(f"{day}1:00", "set", "S-1", status="done"),
        test_story.ev(f"{day}1:01", "set", "S-2", status="done"),
        test_story.ev(f"{day}2:00", "set", "S-2", status="open", reason="more"),
        test_story.ev("2026-12-28T10:00", "set", "S-2", status="done"),
    ]
    old: list[core.change.Line] = v0_3_9_to_v0_3_10.old_ledger.parse(
        "\n".join(made).encode("utf-8")
    )
    with project(old_lines(*made)) as repo:
        events: list[core.change.Line] = persistence.reading.read_events(repo)
        for sid in ("S-1", "S-2"):
            before: str = stages.record.render_stage_record(old, sid)
            assert stages.record.is_current(before, events, sid), before
            since: str = stages.record.render_stage_record(events, sid, repo)
            assert stages.record.is_current(since, events, sid), since
            assert "2026/12-W52-ledger.jsonl:" in since, since
            assert not any(str(n) in since for n, _ in events), since
        assert not stages.record.is_current(
            stages.record.render_stage_record(old[:4], "S-2"), events, "S-2"
        )


# ---- writing ------------------------------------------------------------------------


def rk(repo: Path, *argv: str) -> str:
    """What a ledger command prints; it must succeed."""
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        code: int = ledger.cli.main([*argv, "--repo", str(repo)])
    assert code == 0, (argv, out.getvalue())
    return out.getvalue()


def log(repo: Path, title: str, ts: str = "") -> str:
    """Logs a task, dated `ts` when that is given; the number it got."""
    made: list[str] = []

    def build(state: core.entry.State) -> list[core.change.Event]:
        """The line of the new task."""
        made.append(entry_types.naming.next_id(state, "T"))
        ev: core.change.Event = project_pkg.session.make_event("lead", "add", made[0], {
            "type": "task", "title": title, "status": "open",
        })
        return [{**ev, "ts": ts or ev["ts"]}]

    assert persistence.writing.append(repo, build)[made[0]].title == title
    return made[0]


def titles(repo: Path) -> list[str]:
    """The titles of all entries, as a command reads them."""
    return [e.title for e in persistence.reading.load(repo).values()]


def weeks(repo: Path) -> dict[str, bytes]:
    """The weekly files with what is in them."""
    folder: Path = repo / ledger.constants.DIR_REL
    return {
        name: (folder / name).read_bytes() for name in sorted(jsonl.weekly.stats(repo))
    }


def now_file(repo: Path) -> Path:
    """The file of the week of now."""
    ts: str = str(project_pkg.session.make_event("lead", "set", "T-1", {})["ts"])
    return repo / ledger.constants.DIR_REL / jsonl.weekly.week_name(ts)


@contextlib.contextmanager
def repairing() -> Iterator[None]:
    """As under rk, which repairs numbers that are used twice."""
    persistence.repair.REPAIRS.start()
    try:
        yield
    finally:
        persistence.repair.REPAIRS.stop()


def test_what_commands_write() -> None:
    """R2, R5: a few commands give the entries that they should; each new line stands in
    the week of its own date, has the id of every number and a sum that fits, and
    pm/ledger.jsonl stays the marker."""
    made: list[str] = [
        test_story.add("2026-12-21T10:00", "S-1", "stage", "one", "open", ""),
        test_story.add("2026-12-21T10:01", "S-2", "stage", "two", "open", ""),
        test_story.add("2026-12-21T10:02", "T-1", "task", "first", "open", "S-1"),
    ]
    commands: tuple[tuple[str, ...], ...] = (
        ("add", "task", "second", "--desc", "d", "--note", "n", "--link", "T-1",
         "--stage", "S-1"),
        ("add", "decision", "third", "--desc", "d", "--then", "T-2", "--because", "y",
         "--link", "T-2", "--owner", "lead"),
        ("set", "T-1", "--note", "n", "--link", "D-1"),
        ("stage-claim", "S-1"),
        ("stage-claim", "S-2"),  # ends the claim on S-1
        ("close", "T-2", "--note", "done", "--checked", "seen"),
        ("reopen", "T-2", "--note", "again"),
    )
    want: dict[str, Line] = {
        "S-1": {"title": "one", "status": "open", "claim": ""},
        "S-2": {"title": "two", "status": "open", "claim": "one-session"},
        "T-1": {"title": "first", "stage": "S-1", "note": "n\nn", "links": ["D-1"]},
        "T-2": {
            "title": "second", "stage": "S-1", "status": "open", "links": ["T-1"],
            "note": "n\ndone\nagain", "desc": "d",
            "extra": {"reason": "again", "checked": "seen"},
        },
        "D-1": {
            "title": "third", "stage": "", "status": "done", "links": ["T-2"],
            "desc": "d", "extra": {"because": "y", "then": "T-2"},
        },
    }
    with project(old_lines(*made)) as repo:
        before: dict[str, bytes] = weeks(repo)
        with mock.patch.dict(os.environ, {"RK_SESSION_ID": "one-session"}):
            for argv in commands:
                rk(repo, *argv)
        assert {
            i: {k: e[k] for k in want.get(i, {})} for i, e in entries(repo).items()
        } == want
        assert (repo / "pm/ledger.jsonl").read_bytes() == jsonl.weekly.marker(PROJECT)
        for name, data in weeks(repo).items():
            for line in data[len(before.get(name, b"")):].split(b"\n")[:-1]:
                ev: Line = json.loads(line)
                if "ledger" in ev:
                    continue
                assert jsonl.weekly.week_name(str(ev["ts"])) == name, line
                assert set(core.numbers.named_ids(ev)) == set(
                    core.change.line_ids(ev)
                ), line
                assert jsonl.line.sum_fits(line), line
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            same(repo, con, "commands")


def test_a_write_beside_damage() -> None:
    """R9, R10: half a line stays alone, a damaged first line is written once more, and
    a file of another project is not touched."""
    with project() as repo:
        log(repo, "first")
        week: Path = now_file(repo)
        week.write_bytes(week.read_bytes() + b'{"ts": "2026-12-25T10:00:00+01:00", "wh')
        log(repo, "after half a line")
        assert titles(repo) == ["first", "after half a line"]
        good: bytes = week.read_bytes()
        week.write_bytes(b"#" + good)
        log(repo, "after a damaged first line")
        assert len(titles(repo)) == 3
        assert jsonl.weekly.projects(week.read_bytes()) == [PROJECT]
        foreign: bytes = jsonl.weekly.head("0" * 16, week.relative_to(
            repo / ledger.constants.DIR_REL).as_posix()) + b"{}\n"
        week.write_bytes(foreign)
        undone: list[bool] = []
        try:
            persistence.writing.append(
                repo,
                lambda _: [
                    project_pkg.session.make_event(
                        "lead",
                        "add",
                        "T-9",
                        {
                            "type": "task",
                            "title": "x",
                            "status": "open",
                        },
                    )
                ],
                lambda: undone.append(True),
            )
        except ledger.errors.LedgerError as err:
            assert "another project" in str(err) and "nothing was written" in str(err)
        else:
            raise AssertionError("written into another project's file")
        assert undone and week.read_bytes() == foreign
    first, second, change = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t1", "open", ""),
        test_story.add("2026-12-21T10:01", "T-2", "task", "t2", "open", ""),
        test_story.ev("2026-12-21T10:02", "set", "T-2", note="n"),
    )
    for rest in ([second[:-9]], [change]):  # its number is not given again
        with project([first, *rest]) as repo:
            assert log(repo, "after the damage") == "T-3", rest


def test_all_lines_of_a_write_or_none() -> None:
    """R9: the disk is full at the second of two files; the first is as it was."""
    with project() as repo:
        log(repo, "first", "2026-12-22T10:00:00+01:00")
        before: dict[str, bytes] = {k: v for k, v in weeks(repo).items() if v}
        real: Callable[[BinaryIO, bytes], None] = jsonl.lock.write_whole
        calls: list[int] = []

        def full(fh: BinaryIO, data: bytes) -> None:
            """The second write fails."""
            calls.append(1)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            real(fh, data)

        new: list[core.change.Event] = [
            {**project_pkg.session.make_event("lead", "add", f"T-{n}", {
                "type": "task", "title": "x", "status": "open",
            }), "ts": f"2026-12-{day}T10:00:00+01:00"}
            for n, day in ((2, 23), (3, 30))
        ]
        with mock.patch.object(jsonl.lock, "write_whole", full):
            try:
                persistence.writing.append(repo, lambda _: new)
            except ledger.errors.LedgerError as err:
                assert "nothing was written" in str(err)
            else:
                raise AssertionError("no error")
        assert len(calls) == 2
        assert {k: v for k, v in weeks(repo).items() if v} == before
        assert titles(repo) == ["first"]


def test_a_command_ends_a_number_used_twice() -> None:
    """The entry added later gets the next free number, by a reader and by a writer; the
    receipt names it once. Without rk around it the double number is an error."""
    for n, use in enumerate((titles, lambda repo: log(repo, "new"))):
        with project() as repo:
            for k, uid in enumerate(("a" * 16, "b" * 16)):
                jsonl.append.write_lines(repo, [jsonl.line.summed({
                    "ts": f"2026-12-22T10:00:0{k}+01:00", "who": "lead", "ev": "add",
                    "id": "T-4", "ids": {"T-4": uid},
                    "f": {"type": "task", "title": f"of {uid[0]}", "status": "open"},
                })])
            try:
                persistence.reading.load(repo)
            except ledger.errors.DuplicateId:
                pass
            else:
                raise AssertionError("two entries have one number")
            with repairing():
                use(repo)
                said: list[str] = persistence.repair.REPAIRS.take()
            assert len(said) == 1 and '"of b"' in said[0] and "T-5" in said[0], said
            _, add, move = map(json.loads, ledger_lines.read(repo)[:3])
            assert move["ev"] == "renumber" and move["seen"] == add["sum"], move
            state: core.entry.State = dict(persistence.reading.load(repo))
            assert [state[x].title for x in ("T-4", "T-5")] == ["of a", "of b"]
            assert len(state) == 2 + n, list(state)
            older: bytes = jsonl.line.summed({
                "ts": "2026-12-22T10:00:05+01:00", "who": "rk", "ev": "renumber",
                "id": "T-4", "f": {"to": "T-7"}, "ids": {"T-4": "b" * 16},
            })
            jsonl.append.write_lines(repo, [older])
            persistence.repair.REPAIRS.keep(said)
            told: str = " ".join(importing.notices.untold(repo))
            assert "is now T-7" in told and "is now T-5" not in told, told
            jsonl.append.write_lines(repo, [jsonl.line.summed({
                "ts": f"2026-12-22T11:00:0{k}+01:00", "who": "lead", "ev": "add",
                "id": eid, "ids": {eid: uid * 16},
                "f": {"type": kind, "title": uid, "status": "open"},
            }) for k, (uid, eid, kind) in enumerate((
                ("c", "T-8", "task"), ("d", "T-8", "task"), ("e", "T-8", "task"),
                ("f", "S-1", "stage"), ("9", "S-1", "stage"),
            ))])
            with repairing():
                got: dict[str, str] = {
                    e.title: e.id for e in persistence.reading.load(repo).values()
                }
            persistence.repair.REPAIRS.take()
            assert [got[x] for x in "cdef9"] == ["T-8", "T-9", "T-10", "S-1", "S-2"]


def hook_says(repo: Path, *argv: str) -> str:
    """What `rk session-start` or `rk pointers` prints, for the prompt "rk list"."""
    out: io.StringIO = io.StringIO()
    typed: mock.Mock = mock.Mock(buffer=io.BytesIO(b"what did we decide on gamma"))
    with mock.patch.object(sys, "stdin", typed), contextlib.redirect_stdout(out):
        assert hook.start_text.main(
            [*argv, "--repo", str(repo)], lambda words, _: (0, rk(repo, *words))
        ) == 0
    return out.getvalue()


def test_hooks_do_not_build_the_index() -> None:
    """R7: without an index a prompt gets one line, a question to the user and an edit
    get none, and none of them builds one; a session start does, up to a size. With an
    index each of them ends a double number, and the next prompt tells it, once, with
    the entries whose texts still have it."""
    with project(sample()) as repo, mock.patch.dict(
        os.environ, {"RK_SESSION_ID": "one-session"}
    ):
        for kind, want in (("prompt", hook.start_text.NOT_BUILT + "\n"), ("ask", ""),
                           ("file", "")):
            assert hook_says(repo, "pointers", "--kind", kind) == want, kind
            assert not sqlite.current.is_built(repo, PROJECT), kind
        with mock.patch.object(hook.start_text, "BUILD_MAX", 10):
            assert hook_says(repo, "session-start") == hook.start_text.NOT_BUILT + "\n"
        assert not sqlite.current.is_built(repo, PROJECT)
        assert hook.start_text.NOT_BUILT not in hook_says(repo, "session-start")
        assert sqlite.current.is_built(repo, PROJECT)
        assert hook.start_text.NOT_BUILT not in hook_says(
            repo, "pointers", "--kind", "prompt"
        )
        for uid in ("a" * 16, "b" * 16):
            jsonl.append.write_lines(repo, [jsonl.line.summed({
                "ts": f"2027-01-02T10:00:0{'ab'.index(uid[0])}+01:00", "who": "lead",
                "ev": "add", "id": "T-900", "ids": {"T-900": uid},
                "f": {"type": "task", "title": uid[0], "status": "open",
                      "desc": "after T-900" if uid[0] == "b" else "T-9001"},
            })])
        with repairing():
            for kind, times in (("ask", 0), ("file", 0), ("prompt", 1), ("prompt", 0)):
                said: str = hook_says(repo, "pointers", "--kind", kind)
                assert said.count('two entries were T-900: "b"') == times, (kind, said)
                assert said.count("texts of T-901:") == times, (kind, said)
        assert {"a", "b"} <= {e.title for e in persistence.reading.load(repo).values()}
        jsonl.append.write_lines(repo, [jsonl.line.summed({
            "ts": "2027-01-02T11:00:00+01:00", "who": "lead", "ev": "add",
            "id": "T-950", "ids": {"T-950": "c" * 16},
            "f": {"type": "task", "title": "c", "status": "open"},
        })])
        with mock.patch.object(
            hook.start_text, "_recall", return_value=("", None)
        ), mock.patch.object(
            hook.start_text, "_gave_up", return_value=True
        ), mock.patch.object(os, "_exit"):
            said = hook_says(repo, "pointers", "--kind", "prompt")
        assert said == hook.start_text.BEHIND + "\n", said


def rk_said(repo: Path, *command: str) -> str:
    """What one rk command prints for the user, on both ways."""
    out: io.StringIO = io.StringIO()
    argv: list[str] = ["rk", *command, "--repo", str(repo)]
    with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
        with contextlib.redirect_stderr(out):
            rk_pkg.main()
    return out.getvalue()


def without(repo: Path, table: str) -> None:
    """Takes `table` out of the index of `repo`, which is up to the ledger."""
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        con.execute(f"DROP TABLE {table}")


# ---- the project, and rk doctor -----------------------------------------------------


def found(repo: Path, group: str) -> list[str]:
    """The lines of one group of rk doctor."""
    events: list[core.change.Line] = persistence.reading.read_events(repo)
    return [
        line
        for _, g, line in reports.doctor.findings(
            repo,
            events,
            entry_types.fold.fold(events),
            None,
            True,
        )[0]
        if g == group
    ]


def three_tasks() -> list[str]:
    """Three old lines, one of them in another week."""
    return old_lines(*(
        test_story.add(f"2026-12-{day}T10:00", f"T-{n}", "task", f"t{n}", "open", "")
        for n, day in ((1, 21), (2, 22), (3, 28))
    ))


def commit_all(repo: Path) -> None:
    """A commit of everything."""
    test_story.git(repo, "add", "-A")
    test_story.commit(repo, "all")


@contextlib.contextmanager
def committed(lines: list[str]) -> Iterator[Path]:
    """As `project`, with everything in git."""
    with project(lines) as repo:
        test_story.git(repo, "init", "-q")
        (repo / ".gitignore").write_text("pm/.index/\n")
        commit_all(repo)
        yield repo


def test_a_project_without_its_marker_is_found() -> None:
    """Weekly files alone are a project: the one around it is not taken, and a worktree
    leads to them."""
    with project() as outer:
        main: Path = outer / "inner"
        ledger_lines.write(main, three_tasks(), PROJECT)
        (main / ledger_lines.LEDGER).unlink()
        (outer / "bare" / ledger.constants.DIR_REL).mkdir(parents=True)
        for name, want in (("inner", main), ("bare", outer)):
            below: Path = outer / name / "src/deep"
            below.mkdir(parents=True)
            assert project_pkg.place.find_repo(below) == want, name
        (main / ".git/worktrees/wt").mkdir(parents=True)
        tree: Path = outer.parent / "wt"
        tree.mkdir()
        (tree / ".git").write_text(f"gitdir: {main}/.git/worktrees/wt\n")
        assert project_pkg.place.find_repo(tree) == main


def test_doctor_names_lines_that_head_has() -> None:
    """A line of HEAD that no file has any more is damage; one that stands elsewhere,
    in another order or behind a Windows line end is none."""
    with committed(three_tasks()) as repo:
        folder: Path = repo / ledger.constants.DIR_REL
        first, second = sorted(jsonl.weekly.stats(repo))
        assert found(repo, reports.doctor.G_HEAD) == []
        head, *rows = (folder / first).read_bytes().splitlines(keepends=True)
        for data in (
            head + rows[1] + rows[0], b"".join([head, *rows]).replace(b"\n", b"\r\n"),
        ):
            (folder / first).write_bytes(data)
            assert found(repo, reports.doctor.G_HEAD) == [], data
        (folder / first).write_bytes(head + rows[1])
        (said,) = found(repo, reports.doctor.G_HEAD)
        assert first in said and "T-1" in said and "T-2" not in said, said
        with (folder / second).open("ab") as fh:  # not changed otherwise
            fh.write(rows[0])
        assert found(repo, reports.doctor.G_HEAD) == []
        commit_all(repo)
        (folder / first).unlink()
        (said,) = found(repo, reports.doctor.G_HEAD)
        assert "T-2" in said and "T-1" not in said, said


def test_doctor_counts_the_lines_of_a_closed_stage() -> None:
    """The lines up to the close that no commit has, also right after the move, when the
    last commit has them in one file."""
    old: list[str] = [
        test_story.add("2026-12-21T10:00", "S-1", "stage", "01-one", "open", ""),
        test_story.ev("2026-12-22T10:00", "set", "S-1", note="n"),
    ]
    close: str = test_story.ev("2026-12-28T10:00", "set", "S-1", status="done")
    later: str = test_story.ev("2026-12-29T10:00", "set", "S-1", note="m")
    lines: list[str] = old_lines(*old, close, later)
    with committed(lines[:2]) as repo:
        ledger_lines.append(repo, *lines[2:])
        (said,) = found(repo, reports.doctor.G_UNCOMMITTED)
        assert ": 1 ledger lines" in said, said
        commit_all(repo)
        assert found(repo, reports.doctor.G_UNCOMMITTED) == []
    with project(lines) as repo:
        marker: bytes = (repo / ledger_lines.LEDGER).read_bytes()
        (repo / ledger_lines.LEDGER).write_text("\n".join([*old, close]) + "\n")
        test_story.git(repo, "init", "-q")
        test_story.git(repo, "add", ledger_lines.LEDGER)
        test_story.git(repo, "commit", "-q", "-m", "before the move")
        (repo / ledger_lines.LEDGER).write_bytes(marker)
        assert found(repo, reports.doctor.G_UNCOMMITTED) == []


def test_weeks_that_git_does_not_have() -> None:
    """R20: rk doctor and the session start name them, before the rule files; nothing
    when pm/ is local only."""
    with committed(three_tasks()) as repo:
        behind: list[str] = ["AGENTS.md old", "pm/kinds/paper.md old"]
        before: list[str] = reports.doctor._kit_lines(repo, behind)
        assert found(repo, reports.doctor.G_UNTRACKED) == []
        ledger_lines.append(repo, *old_lines(
            test_story.add("2027-01-05T10:00", "T-4", "task", "t4", "open", "")
        ))
        (said,) = found(repo, reports.doctor.G_UNTRACKED)
        assert "2027/01-W01-ledger.jsonl" in said, said
        first, *others = reports.doctor._kit_lines(repo, behind)
        assert "2027/01-W01-ledger.jsonl" in first and len(others) == 1, first
        for text in (said, first):  # what they print works from any folder
            assert "git add " in text, text
            test_story.git(repo, "reset", "-q")
            test_story.git(repo / "pm", *shlex.split(text[text.index("git add "):])[1:])
        assert reports.doctor._kit_lines(repo, behind) == before
        test_story.git(repo, "rm", "-q", "-r", "--cached", "pm/ledger")
        (repo / "pm/config.json").write_text('{"pm": "local"}\n')
        assert not any("git add" in x for x in reports.doctor._kit_lines(repo, []))


def test_doctor_names_a_missing_join_rule() -> None:
    """DB-415: an rk 0.3.9 takes the rule out of .gitattributes, and git then stops at
    each pull. The rule that rk doctor names is the kit's, and it ends the line."""
    with committed(three_tasks()) as repo:
        rules: Path = repo / ".gitattributes"
        rules.write_text("pm/ledger.jsonl merge=union text eol=lf\n")
        (said,) = found(repo, reports.doctor.G_JOIN)
        assert "rk sync --write" in said, said
        kit_rules: str = (
            Path(rk_pkg.__file__).parents[1] / "template/gitattributes"
        ).read_text(encoding="utf-8")
        assert said.split(": rk")[0] in kit_rules.splitlines(), said
        rules.write_text(kit_rules)
        assert found(repo, reports.doctor.G_JOIN) == []


def test_doctor_names_a_line_that_stands_for_two_entries() -> None:
    """R20: two computers moved the ledger, each by itself, and an old line got the ids
    of two entries. The same line in two files is none of that."""
    add, change = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.ev("2026-12-22T10:00", "set", "T-1", note="n"),
    )
    with project([add, change, change]) as repo:
        assert found(repo, reports.doctor.G_TWICE) == []
        plain_line: bytes = jsonl.line.without_ids(change.encode())
        ledger_lines.append(
            repo,
            v0_3_9_to_v0_3_10.old_ledger.with_ids(
                plain_line, {"T-1": "0" * 16}
            ).decode(),
        )
        (said,) = found(repo, reports.doctor.G_TWICE)
        assert "T-1" in said and "2026/12-W52-ledger.jsonl:5" in said, said
        ledger_lines.append(repo, *old_lines(
            test_story.add("2026-12-22T11:00", "S-1", "stage", "s", "done", ""),
            test_story.ev("2026-12-22T11:01", "claim", "S-1", session="x"),
        ))
        (said,) = found(repo, reports.doctor.G_CLAIM_IGNORED)
        assert "S-1" in said and "2026/12-W52-ledger.jsonl:7" in said, said
    # tied to another entry only in a link: it counts once
    one, two, link = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.add("2026-12-21T11:00", "T-2", "task", "u", "open", ""),
        test_story.ev("2026-12-22T10:00", "set", "T-1", links=["T-2"]),
    )
    ids: dict[str, str] = {**json.loads(link)["ids"], "T-2": "0" * 16}
    twin: str = v0_3_9_to_v0_3_10.old_ledger.with_ids(
        jsonl.line.without_ids(link.encode()), ids
    ).decode()
    with project([one, two, link, twin]) as repo:
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            assert len(sqlite.lines.lines_of(con, repo, ["T-1"])["T-1"]) == 2
        assert len(persistence.reading.read_events(repo)) == 3


# ---- what comes while a command writes ----------------------------------------------


@contextlib.contextmanager
def meanwhile(what: Callable[[], object]) -> Iterator[None]:
    """`what` happens when the lines are written and the index is not opened again."""
    real: Callable[..., sqlite3.Connection] = sqlite.current.awaited
    calls: list[int] = []

    def late(repo: Path, **wait: bool) -> sqlite3.Connection:
        """The second look into the index is the one after the write."""
        calls.append(1)
        if len(calls) == 2:
            what()
        return real(repo, **wait)

    with mock.patch.object(sqlite.current, "awaited", late):
        yield
    assert len(calls) > 1, "nothing was written"


def test_an_older_file_right_after_the_write() -> None:
    """A sync service puts the file of before over the new line: the command has its
    entry all the same, and the line is there again, once."""
    with project() as repo:
        log(repo, "first")
        week: Path = now_file(repo)
        older: bytes = week.read_bytes()
        with meanwhile(lambda: week.write_bytes(older)):
            said: str = rk_said(
                repo, "add", "task", "second", "--desc", "d", "--note", "n"
            )
        assert "logged T-2" in said and "error" not in said, said
        assert titles(repo) == ["first", "second"]
        assert week.read_bytes().count(b'"title": "second"') == 1
        assert "second" in (repo / "pm/STATUS.md").read_text(encoding="utf-8")
        with mock.patch.object(
            jsonl.lock, "git_at_work", return_value=True
        ), mock.patch.object(jsonl.lock, "let_git_finish", return_value=False):
            said = rk_said(repo, "add", "task", "third", "--desc", "d", "--note", "n")
        assert "cannot make sure" in said and "T-3" in said, said


def test_a_lock_that_a_killed_git_left() -> None:
    """One command waits for it, not each; all say that rk cannot make sure. Another
    lock is waited for, and so is the known one while git changes its folder."""
    slept: list[float] = []
    clock: Callable[[], float] = time.monotonic

    def waited(title: str) -> bool:
        """Logs a task; whether rk waited as long as it does for git."""
        slept.clear()
        said: str = rk_said(repo, "add", "task", title, "--desc", "d", "--note", "n")
        assert "logged T-" in said and "cannot make sure" in said, said
        return sum(slept) >= jsonl.lock.GIT_MAX_S - 1

    with project() as repo, mock.patch.object(
        time, "sleep", slept.append
    ), mock.patch.object(time, "monotonic", lambda: clock() + sum(slept)):
        test_story.git(repo, "init", "-q")
        lock: Path = repo / ".git/index.lock"
        for name in ("first", "another"):
            lock.write_text(name)
            os.utime(lock.parent, (1, 1))  # nothing else happens there
            assert waited(name), name
            assert not waited(f"{name} again"), name
        with mock.patch.object(jsonl.lock, "GIT_QUIET_S", time.time() * 2):
            assert waited("git is at work")
        assert len(titles(repo)) == 5


def test_the_text_of_a_line_that_an_older_copy_took() -> None:
    """The message names a file with the text of what this computer wrote, and rk migrate
    --from takes it in, also when no line of it is left in the ledger."""
    with project() as repo:
        week: Path = now_file(repo)
        rk_said(repo, "add", "event", "lost", "--desc", "d")
        week.write_bytes(jsonl.weekly.head(PROJECT, jsonl.weekly.week_name(
            str(json.loads(week.read_bytes().split(b"\n")[1])["ts"])
        )))
        kept: Path | None = jsonl.written.wrote_file(repo, jsonl.weekly.marker(PROJECT))
        said: str = rk_said(repo, "list")
        assert f"--from FILE takes in what FILE has more, for example {kept}" in said
        assert titles(repo) == []
        assert "1 line joined (E-1)" in rk_said(repo, "migrate", "--from", str(kept))
        assert titles(repo) == ["lost"]
        assert "gone" not in rk_said(repo, "doctor")
        whole: bytes = week.read_bytes()
        for data, told in ((whole.replace(b'"lost"', b'"found"'), 1), (whole, 0)):
            week.write_bytes(data)  # a word corrected by hand, and back again
            for command, times in (("list", told), ("list", 0), ("doctor", told)):
                said = rk_said(repo, command)
                assert said.count("somebody changed") == times, (command, said)
                assert "gone" not in said, (command, said)
            rk_said(repo, "index", "drop")
            assert "gone" not in rk_said(repo, "doctor")


def test_a_lost_line_that_the_index_never_saw() -> None:
    """An older copy takes a line of this computer, and the index is dropped or was held
    by another program during the write: a command says it once, rk doctor each time,
    until the line is back, or the user puts the file with its text away."""
    for held in (False, True):
        with project() as repo:
            log(repo, "first")
            week: Path = now_file(repo)
            older: bytes = week.read_bytes()
            path: Path = sqlite.database.index_dir(repo) / sqlite.database.INDEX_FILE
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as con:
                if held:
                    con.execute("BEGIN IMMEDIATE")
                with mock.patch.object(sqlite.current, "WAIT_MAX_S", 0.3):
                    rk_said(repo, "add", "event", "lost", "--desc", "d")
            whole: bytes = week.read_bytes()
            week.write_bytes(older)
            if not held:
                for x in sorted(path.parent.glob(f"{path.name}*")):
                    x.unlink()
            assert "gone (E-1)" in (said := rk_said(repo, "list")), (held, said)
            assert "gone" not in rk_said(repo, "list"), held
            for _ in range(2):
                assert "gone (E-1)" in rk_said(repo, "doctor"), held
                rk_said(repo, "index", "drop")
            week.write_bytes(whole)
            assert "gone" not in rk_said(repo, "doctor"), held
            week.write_bytes(older)
            kept: Path | None = jsonl.written.wrote_file(
                repo, jsonl.weekly.marker(PROJECT)
            )
            assert kept is not None and "gone (E-1)" in rk_said(repo, "doctor")
            rk_said(repo, "add", "event", "next", "--desc", "d")
            now: dict[str, Line] = entries(repo)  # E-1 is not given a second time
            assert "E-1" not in now and now["E-2"]["title"] == "next", (held, now)
            kept.rename(kept.with_suffix(".aside"))  # as rk doctor advises
            rk_said(repo, "index", "drop")
            assert "gone" not in rk_said(repo, "doctor"), held
    with committed([]) as repo:
        log(repo, "first")
        commit_all(repo)
        test_story.git(repo, "checkout", "-q", "-b", "side")
        log(repo, "on a branch")
        commit_all(repo)
        test_story.git(repo, "checkout", "-q", "-")
        said = rk_said(repo, "list")  # rk doctor names them all the same
        assert "gone" not in said, said
        log(repo, "a mistake")
        commit_all(repo)
        week = now_file(repo)
        week.write_bytes(b"".join(
            x for x in week.read_bytes().splitlines(keepends=True) if b"mistake" not in x
        ))
        commit_all(repo)
        assert "1 line that" in (said := rk_said(repo, "list")), said
        for _ in range(4):  # there and back, twice
            test_story.git(repo, "checkout", "-q", "-")
            assert "gone" not in (said := rk_said(repo, "list")), said


# ---- runner -------------------------------------------------------------------------


def main() -> int:
    """Runs every test, or those named on the command line."""
    tests: dict[str, Callable[[], None]] = {
        k: v for k, v in globals().items() if k.startswith("test_") and callable(v)
    }
    failed: list[str] = []
    for name in sys.argv[1:] or list(tests):
        try:
            tests[name]()
            print(f"PASS {name}")
        except Exception:
            failed.append(name)
            print(f"FAIL {name}\n{traceback.format_exc()}")
    print(f"{len(failed)} failed" if failed else "all passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
