#!/usr/bin/env python3
"""Tests for a ledger kept as one file per week: how it is read and written
(search/partsindex.py, core/book.py). The judge is the old form, with the same lines.
Run: python3 -I test_weeks.py (PASS/FAIL per test)."""

from __future__ import annotations

import concurrent.futures
import contextlib
import io
import json
import os
import random
import sqlite3
import sys
import tempfile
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
from research_kit.scripts import rk as rk_cli  # noqa: E402
from research_kit.scripts.agents import brief  # noqa: E402
from research_kit.scripts.hook import start_text  # noqa: E402
from research_kit.scripts.ledger import cli  # noqa: E402
from research_kit.scripts.ledger.core import (  # noqa: E402
    book, clashes, merge, model, parts, store,
)
from research_kit.scripts.ledger.search import index, partsindex, query  # noqa: E402
from research_kit.scripts.ledger.stage_ops import record  # noqa: E402
from research_kit.scripts.ledger.story import data  # noqa: E402
from research_kit.scripts.ledger.viewer import (  # noqa: E402
    answers, entries as viewer_entries, notes,
)

_NET: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
os.environ["XDG_CACHE_HOME"] = str(Path(_NET.name) / "cache")
os.environ.pop("RK_INDEX_DIR", None)
os.environ.pop("RK_INDEX_FTS", None)

PROJECT: str = "2759968089795531"
START: datetime = datetime.fromisoformat("2026-12-26T09:00:00+01:00")
WORDS: tuple[str, ...] = ("alpha", "beta", "gamma", "delta")
Rows = dict[str, list[tuple[object, ...]]]
Line = dict[str, object]
SHARED: tuple[str, ...] = ("entries", "events", "links", "files")  # both forms fill them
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
    return {i: plain(e) for i, e in model.fold(store.parse(raw)).items()}


def plain(e: model.Entry) -> Line:
    """An entry without the numbers of its lines."""
    return {k: v for k, v in vars(e).items() if k != "lines"}


def in_index(con: sqlite3.Connection) -> dict[str, Line]:
    """The entries that an index holds, as `fold_old` gives them."""
    return {
        r["id"]: plain(model.Entry(**json.loads(r["json"])))
        for r in con.execute("SELECT id, json FROM entries")
    }


def entries(repo: Path) -> dict[str, Line]:
    """The entries of `repo` as a command gets them."""
    with contextlib.closing(index.exact(repo)) as con:
        return in_index(con)


def words(con: sqlite3.Connection) -> list[tuple[object, ...]]:
    """Every word of the full-text table with its place."""
    if index.backend(con) != "fts5":
        return []
    con.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS temp.words "
        "USING fts5vocab(main, fts, instance)"
    )
    return sorted(tuple(r) for r in con.execute("SELECT * FROM temp.words"))


def rows(con: sqlite3.Connection) -> Rows:
    """All that an index says of the ledger, but for the lines that are gone."""
    tables: dict[str, str] = {
        **{t: f"SELECT * FROM {t}" for t in index.DERIVED}, **BY_NAME,
    }
    out: Rows = {
        t: sorted(tuple(r) for r in con.execute(q)) for t, q in tables.items()
    }
    return {**out, "words": words(con)}


def anew(repo: Path) -> Rows:
    """The rows of an index that is built from the files as they are."""
    with tempfile.TemporaryDirectory() as d:
        with mock.patch.dict(os.environ, {"RK_INDEX_DIR": d}):
            with contextlib.closing(index.open_index(repo)) as con:
                return rows(con)


def of_old_form(repo: Path) -> Rows:
    """The shared rows that today's filler makes of the same lines in one file, each
    line under the number that it has in the weekly index."""
    numbered, _ = book.old_form(repo)
    line: dict[object, int] = dict(enumerate((n for n, _ in numbered), 1))
    with tempfile.TemporaryDirectory() as d:
        old: Path = Path(d).resolve() / "repo"
        ledger_lines.write(old, [text.decode("ascii") for _, text in numbered])
        with contextlib.closing(index.open_index(old)) as con:
            files: dict[int, int] = index.places(con)
            for n in line:
                assert files.get(int(str(n)), n) == n, "the text is not in order"
            rid: dict[object, int] = {
                r["rid"]: line[r["first_line"]]
                for r in con.execute("SELECT rid, first_line FROM entries")
            }
            got: Rows = rows(con)
            for name, at in (("entries", ("first_line", "last_line")), ("events", ())):
                got[name] = [
                    _numbered(dict(zip(_columns(con, name), r)), name, at, line, rid)
                    for r in got[name]
                ]
    got["words"] = sorted(
        (term, rid[doc], *more) for term, doc, *more in got["words"]
    )
    return {k: sorted(got[k]) for k in (*SHARED, "words")}


def _columns(con: sqlite3.Connection, table: str) -> list[str]:
    """The names of the columns of `table`."""
    return [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]


def _numbered(
    row: Line, table: str, at: tuple[str, ...], line: dict[object, int],
    rid: dict[object, int],
) -> tuple[object, ...]:
    """A row of `of_old_form` with the numbers of the weekly index."""
    if table == "events":
        return (line[row["line"]], *list(row.values())[1:])
    e: Line = json.loads(str(row["json"]))
    own: object = e["lines"]
    assert isinstance(own, list)
    e["lines"] = [line[n] for n in own]
    new: Line = {k: line[row[k]] for k in at}
    text: str = json.dumps(e, ensure_ascii=False)
    return tuple({**row, **new, "rid": rid[row["rid"]], "json": text}.values())


def same(repo: Path, con: sqlite3.Connection, where: object) -> None:
    """The index `con`, which grew, holds what one built anew holds (R6), and that is
    what the reader of the old form makes of the same lines."""
    grown, new, old = rows(con), anew(repo), of_old_form(repo)
    grown["entries"], new["entries"], old["entries"] = (
        [(*x[:-5], json.loads(str(x[-5])), *x[-4:]) for x in rows_["entries"]]
        for rows_ in (grown, new, old)
    )
    for table in new:
        assert grown[table] == new[table], (where, table, "grown is not as anew")
    for table in old:
        assert new[table] == old[table], (where, table, new[table], old[table])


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
        return parts.summed({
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
        self.folder: Path = repo / parts.DIR_REL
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
        name: str = parts.week_name(str(json.loads(line)["ts"]))
        path: Path = self.folder / name
        data: bytes = path.read_bytes() if path.exists() else b""
        if data and not data.endswith(b"\n"):
            data += b"\n"
        if PROJECT not in parts.projects(data):
            data += parts.head(PROJECT, name)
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
            if parts.week_name(str(json.loads(x)["ts"]))[:-6] in path.as_posix()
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
    "bom": lambda rng, x: parts.BOM + x,
}


def life(seed: int, steps: int) -> None:
    """One life of a project, every second one of them with lines from before the move:
    after each change the grown index is the right one."""
    rng: random.Random = random.Random(seed)
    raw, meant = joined(rng) if seed % 2 else (b"", {})
    with project(with_ids(with_on(raw, meant), meant)) as repo:
        files: Files = Files(repo, rng)
        with contextlib.closing(index.open_index(repo)) as con:
            for r in con.execute("SELECT uid, id, prefix, num FROM entries"):
                files.world.uids[r["uid"]] = r["id"]
                top: dict[str, int] = files.world.top
                top[r["prefix"]] = max(top[r["prefix"]], r["num"])
            for n in range(steps):
                did: str = files.one()
                for _ in range(20):
                    try:
                        index.sync(con, repo)
                        break
                    except partsindex.Doubles as err:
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
        read: list[model.Line] = model.numbered_lines(self.raw)
        now: list[model.Line] = clashes.renumbered(read)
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
                x: model.entry_key(adds[x]) for x in clashes.named_ids(line)
                if (ev, eid) != ("add", x)
            }
            line = {**line, "on": on} if on else line
        for x in clashes.named_ids(line):
            meant[model.line_key(line), x] = model.line_key(adds[x])
        self.raw += json.dumps(line).encode("ascii") + b"\n"

    def work(self, meant: dict[tuple[str, str], str], says_on: bool) -> None:
        """A new entry, or a change of one with links to others."""
        state: model.State = model.fold(store.parse(self.raw))
        rng: random.Random = self.rng
        said: str = f"{self.name} {' '.join(rng.choices(WORDS, k=3))}"
        if not state or rng.random() < 0.45:
            p, kind = rng.choice((("T", "task"), ("T", "task"), ("S", "stage")))
            new: Line = {"type": kind, "title": said, "status": "open"}
            self.write("add", model.next_id(state, p), new, meant, says_on)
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
        while new := clashes.repair_lines(model.numbered_lines(self.raw), "rk")[0]:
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
            x: meant[model.line_key(ev), x][:8]
            for x in clashes.named_ids(ev) if (model.line_key(ev), x) in meant
        }
        out.append(json.dumps({**ev, "on": on}).encode("ascii") + b"\n")
    return b"".join(out)


def with_ids(raw: bytes, meant: dict[tuple[str, str], str]) -> list[str]:
    """The lines `raw` with the entry behind each number, as the move writes them."""
    out: list[str] = []
    for line in raw.split(b"\n")[:-1]:
        ev: Line = json.loads(line)
        ids: dict[str, str] = {
            x: meant.get((model.line_key(ev), x), "") for x in clashes.named_ids(ev)
        }
        if ev["ev"] == "renumber":
            ids = {str(ev["id"]): clashes.move_of(0, ev)[2][0]}
        out.append(parts.with_ids(line, ids).decode("ascii"))
    return out


def test_numbers_used_twice() -> None:
    """R4: the entries and their numbers are those of the old reader, in whatever order
    the lines arrive, a few at a time, with and without `on` in them."""
    twice: int = 0
    for seed in range(1, 41):
        rng: random.Random = random.Random(seed)
        raw, meant = joined(rng)
        lines: list[str] = with_ids(raw, meant)
        says_on: bool = b'"on"' in raw
        left: list[str] = rng.sample(lines, k=len(lines))
        with project() as repo, contextlib.closing(index.open_index(repo)) as con:
            while left:
                ledger_lines.append(repo, *left[:5])
                left = left[5:]
                try:
                    index.sync(con, repo)
                except partsindex.Doubles:  # the line that settles it is on its way
                    twice += 1
            got: dict[str, Line] = in_index(con)
            assert got == fold_old(with_on(raw, meant)), seed
            if says_on:
                assert sorted(store.read_file(repo)[0].split(b"\n")) == sorted(
                    raw.split(b"\n")
                ), seed
            moved: partsindex.Moves = partsindex.moved(con)
            assert len(moved) == len({
                clashes.move_of(0, ev)[2][0] for x in raw.split(b"\n")[:-1]
                if (ev := json.loads(x))["ev"] == "renumber"
            }), seed
    assert twice > 20, twice


# ---- single rules -------------------------------------------------------------------


def old_lines(*made: str) -> list[str]:
    """Lines of the old form with their ids, where no number was used twice."""
    adds: dict[str, str] = {
        str(ev["id"]): model.line_key(ev)
        for x in made if (ev := json.loads(x))["ev"] == "add"
    }
    return [
        parts.with_ids(x.encode("utf-8"), {
            i: adds[i] for i in clashes.named_ids(json.loads(x)) if i in adds
        }).decode("utf-8") for x in made
    ]


def sample() -> list[str]:
    """The made-up project of test_story in weekly files."""
    return old_lines(*test_story.ledger_lines())


def test_same_answers_as_the_old_form() -> None:
    """A project that moved: text for text the old ledger, and the same index. Without
    its index it is the same once more (R1)."""
    old: list[str] = test_story.ledger_lines()
    with project(sample()) as repo:
        text: bytes = store.read_file(repo)[0]
        assert sorted(text.decode().splitlines()) == sorted(old)
        with contextlib.closing(index.open_index(repo)) as con:
            same(repo, con, "moved")
            before: Rows = rows(con)
        (index.index_dir(repo) / index.INDEX_FILE).unlink()
        with contextlib.closing(index.open_index(repo)) as con:
            assert rows(con) == before
        assert {i: plain(e) for i, e in store.load(repo).items()} == fold_old(text)


def test_a_clock_that_is_behind_and_a_claim_that_ended() -> None:
    """A change older than its entry's add counts right after it, also from an earlier
    week. A session has one stage: its claim on another one ends, also when that other
    stage is closed later."""
    day: str = "2026-12-21T"
    lines: list[str] = old_lines(
        test_story.add(f"{day}10:00", "T-1", "task", "t", "open", ""),
        test_story.ev("2026-12-14T09:00", "set", "T-1", note="a clock that is behind"),
        test_story.add(f"{day}10:00", "S-1", "stage", "one", "open", ""),
        test_story.add(f"{day}10:01", "S-2", "stage", "two", "open", ""),
        test_story.ev(f"{day}10:02", "claim", "S-1", session="s"),
        test_story.ev(f"{day}10:03", "claim", "S-2", session="s"),
        test_story.ev(f"{day}10:04", "set", "S-2", status="done"),
        test_story.ev(f"{day}10:05", "claim", "S-2", session="s"),
    )
    with project(lines) as repo, contextlib.closing(index.open_index(repo)) as con:
        same(repo, con, "rules")
        got: dict[str, Line] = in_index(con)
        assert got["T-1"]["note"] == "a clock that is behind"
        assert got["S-1"]["claim"] == got["S-2"]["claim"] == ""
        ledger_lines.append(repo, *old_lines(*(
            json.dumps({k: v for k, v in json.loads(x).items() if k != "ids"})
            for x in lines
        ), test_story.ev(f"{day}10:06", "set", "S-1", note="x"))[-1:])
        index.sync(con, repo)
        assert in_index(con)["S-1"]["claim"] == ""


def test_lines_before_the_add_of_their_entry() -> None:
    """The change came with a sync, its add has not: the line waits, and a second add of
    one entry has no effect."""
    first, change = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.ev("2026-12-28T10:00", "set", "T-1", note="n"),
    )
    again: Line = {**json.loads(first), "ts": "2026-12-30T10:00:00+01:00"}
    with project([change]) as repo, contextlib.closing(index.open_index(repo)) as con:
        assert in_index(con) == {} and store.read_file(repo)[0] == b""
        ledger_lines.append(repo, first, json.dumps(again))
        assert index.sync(con, repo) == "part"
        assert in_index(con)["T-1"]["note"] == "n"
        same(repo, con, "late add")


def test_lines_from_a_later_rk() -> None:
    """R15, R16: a field that this rk does not know is kept, a kind of line that it does
    not know is named and stops nothing, `less` and `more` count."""
    add, link, note, new = old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", "", links=["a"]),
        test_story.ev("2026-12-21T10:01", "set", "T-1", colour="blue"),
        test_story.ev("2026-12-21T10:02", "set", "T-1", note="one"),
        test_story.ev("2026-12-21T10:03", "vote", "T-1", yes="3"),
    )
    ev: Line = json.loads(note)
    more: Line = {
        **ev, "ts": "2026-12-21T10:04:00+01:00", "f": {}, "more": {"note": " two"},
        "less": {"links": ["a"]},
    }
    with project([add, link, note, new, json.dumps(more)]) as repo:
        with contextlib.closing(index.open_index(repo)) as con:
            e: Line = in_index(con)["T-1"]
            assert (e["note"], e["links"], e["extra"]) == ("one two", [], {"colour": "blue"})
            (said,) = partsindex.trouble(con)
            assert "2026/12-W52-ledger.jsonl:5" in said and "'vote'" in said, said
            same(repo, con, "later rk")


def test_a_bad_line_stops_nothing_else() -> None:
    """R10: a damaged, unfinished, changed, foreign or lost line is named with its file,
    once; everything else counts."""
    names: tuple[str, str] = ("2026/12-W52-ledger.jsonl", "2026/12-W53-ledger.jsonl")
    lines: list[str] = old_lines(*(
        test_story.add(f"2026-12-{day}T10:00", f"T-{n}", "task", f"t{n}", "open", "")
        for n, day in ((1, 21), (2, 28), (3, 29))
    ))
    with project(lines) as repo:
        folder: Path = repo / parts.DIR_REL
        assert merge.untold(repo) == {}
        good: bytes = (folder / names[0]).read_bytes()
        spoiled: dict[str, tuple[bytes, str]] = {
            "damaged": (good + b'{"ts": 7}\n', f"{names[0]}:3"),
            "unfinished": (good + b'{"ts": "2026-12-2', "not finished"),
            "lost": (parts.head(PROJECT, names[0]), "gone (T-1)"),
            "foreign": (parts.head("0" * 16, names[0]) + b"{}\n", "another project"),
            "first line": (good[1:], "first line is damaged"),
        }
        for what, (data, word) in spoiled.items():
            (folder / names[0]).write_bytes(data)
            said: dict[str, str] = merge.untold(repo)
            assert any(word in x for x in said), (what, said)
            assert {"T-2", "T-3"} <= set(entries(repo)), what
            merge.told(repo, list(said.values()))
            assert merge.untold(repo) == {}, what
            (folder / names[0]).write_bytes(good)
            assert set(entries(repo)) == {"T-1", "T-2", "T-3"}, what
        line: bytes = parts.summed({**json.loads(lines[0]), "id": "T-1"})
        (folder / names[0]).write_bytes(
            parts.head(PROJECT, names[0]) + line.replace(b'"t1"', b'"by hand"') + b"\n"
        )
        assert entries(repo)["T-1"]["title"] == "by hand"
        assert any("somebody changed" in x for x in merge.untold(repo))


def test_another_version_of_rk_builds_nothing() -> None:
    """R21: over weekly files the number of the form counts, not the version."""
    with project(sample()) as repo:
        index.open_index(repo).close()
        with mock.patch.object(index, "_kit", lambda: "9.9.9"):
            with contextlib.closing(index.open_index(repo)) as con:
                assert index.sync(con, repo) == "fresh"
                (kit,) = con.execute("SELECT value FROM meta WHERE key = 'kit'").fetchone()
                assert kit != "9.9.9"


def test_the_viewer_sees_every_file() -> None:
    """R23: a line in last week's file changes /api/head; the lines of an entry come from
    where they stand, under numbers that a page can hold."""
    with project(sample()) as repo:
        before: str = answers.head(repo)["ledger"]
        names: list[str] = sorted(parts.stats(repo))
        path: Path = repo / parts.DIR_REL / names[0]
        path.write_bytes(path.read_bytes() + b"\n")
        assert answers.head(repo)["ledger"] != before
        text: list[model.Line] = store.read_events(repo)
        state: model.State = store.load(repo)
        lines: dict[str, list[model.Line]] = book.lines_of(repo, iter(state))
        for eid, e in state.items():
            own: list[model.Line] = lines[eid]
            assert [(n, ev["ts"], ev["f"]) for n, ev in own] == [
                (n, ev["ts"], ev["f"]) for n, ev in text if ev["id"] == eid
            ], eid
            assert [n for n, _ in own] == e.lines and e.lines[-1] < 2**53, eid
            code, body = answers.entry_data(repo, f"id={eid}")
            assert code == 200, (eid, body)
            uid: str = book.uid_of(repo, store.load(repo), eid)
            at, _ = notes._entries(repo)
            assert at[uid] == at[uid[:8]] == eid
        with contextlib.closing(index.open_index(repo)) as con:
            assert query.search(con, "traceability") is not None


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
    old: list[model.Line] = store.parse("\n".join(made).encode("utf-8"))
    with project(old_lines(*made)) as repo:
        events: list[model.Line] = store.read_events(repo)
        for sid in ("S-1", "S-2"):
            before: str = record.render_stage_record(old, sid)
            assert record.is_current(before, events, sid), before
            since: str = record.render_stage_record(events, sid, repo)
            assert record.is_current(since, events, sid), since
            assert "2026/12-W52-ledger.jsonl:" in since, since
            assert not any(str(n) in since for n, _ in events), since
        assert not record.is_current(
            record.render_stage_record(old[:4], "S-2"), events, "S-2"
        )


# ---- writing ------------------------------------------------------------------------


def rk(repo: Path, *argv: str) -> str:
    """What a ledger command prints; it must succeed."""
    out: io.StringIO = io.StringIO()
    with contextlib.redirect_stdout(out):
        code: int = cli.main([*argv, "--repo", str(repo)])
    assert code == 0, (argv, out.getvalue())
    return out.getvalue()


def log(repo: Path, title: str, ts: str = "") -> str:
    """Logs a task, dated `ts` when that is given; the number it got."""
    made: list[str] = []

    def build(state: model.State) -> list[model.Event]:
        """The line of the new task."""
        made.append(model.next_id(state, "T"))
        ev: model.Event = model.make_event("lead", "add", made[0], {
            "type": "task", "title": title, "status": "open",
        })
        return [{**ev, "ts": ts or ev["ts"]}]

    assert store.append(repo, build)[made[0]].title == title
    return made[0]


def titles(repo: Path) -> list[str]:
    """The titles of all entries, as a command reads them."""
    return [e.title for e in store.load(repo).values()]


def weeks(repo: Path) -> dict[str, bytes]:
    """The weekly files with what is in them."""
    folder: Path = repo / parts.DIR_REL
    return {name: (folder / name).read_bytes() for name in sorted(parts.stats(repo))}


def now_file(repo: Path) -> Path:
    """The file of the week of now."""
    ts: str = str(model.make_event("lead", "set", "T-1", {})["ts"])
    return repo / parts.DIR_REL / parts.week_name(ts)


@contextlib.contextmanager
def repairing() -> Iterator[None]:
    """As under rk, which repairs numbers that are used twice."""
    store.REPAIRS.start()
    try:
        yield
    finally:
        store.REPAIRS.stop()


def test_commands_write_the_same_entries_as_into_one_file() -> None:
    """R2, R5: the same commands on both forms give the same entries; each new line
    stands in the week of its own date, has the id of every number and a sum that fits,
    and pm/ledger.jsonl stays the marker."""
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
    with project(old_lines(*made)) as repo, tempfile.TemporaryDirectory() as d:
        one: Path = Path(d).resolve() / "repo"
        ledger_lines.write(one, made)
        before: dict[str, bytes] = weeks(repo)
        with mock.patch.dict(os.environ, {"RK_SESSION_ID": "one-session"}):
            for argv in commands:
                assert rk(repo, *argv) == rk(one, *argv), argv
        got, want = (
            [{**plain(e), "created": "", "updated": "", "started": ""}
             for e in store.load(x).values()]
            for x in (repo, one)
        )
        assert got == want, (got, want)
        assert (repo / "pm/ledger.jsonl").read_bytes() == parts.marker(PROJECT)
        for name, data in weeks(repo).items():
            for line in data[len(before.get(name, b"")):].split(b"\n")[:-1]:
                ev: Line = json.loads(line)
                if "ledger" in ev:
                    continue
                assert parts.week_name(str(ev["ts"])) == name, line
                assert set(clashes.named_ids(ev)) == set(parts.line_ids(ev)), line
                assert parts.sum_fits(line), line
        with contextlib.closing(index.open_index(repo)) as con:
            same(repo, con, "commands")


def test_a_line_goes_by_its_own_date() -> None:
    """R2: also when the clock is behind the entry's last change, whose time it gets."""
    with project() as repo:
        eid: str = log(repo, "dated", "2027-01-05T10:00:00+01:00")
        store.append(repo, lambda _: [{
            **model.make_event("lead", "set", eid, {"note": "clock behind"}),
            "ts": "2026-12-22T10:00:00+01:00",
        }])
        assert list(weeks(repo)) == ["2027/01-W01-ledger.jsonl"], weeks(repo)
        assert store.load(repo)[eid].note == "clock behind"


def test_twenty_writers_at_once() -> None:
    """R8: each gets a number of its own."""
    with project() as repo:
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            got: list[str] = list(pool.map(
                lambda n: log(repo, f"at once {n}"), range(20)
            ))
        assert len(set(got)) == len(store.load(repo)) == 20, got


def test_a_writer_and_a_busy_index() -> None:
    """R8: another program holds the index, which lacks the newest line. The writer
    waits for it, and when that takes too long it reads the files itself: the number is
    right both times."""
    with project() as repo:
        log(repo, "first")
        path: Path = index.index_dir(repo) / index.INDEX_FILE
        for limit, frees in ((10.0, True), (0.3, False)):
            other: sqlite3.Connection = sqlite3.connect(path, isolation_level=None)
            state: model.State = store.load(repo)
            theirs: str = model.next_id(state, "T")
            other.execute("BEGIN IMMEDIATE")
            ev: model.Event = model.make_event("lead", "add", theirs, {
                "type": "task", "title": "from elsewhere", "status": "open",
            })
            book.write_lines(repo, [parts.summed(
                {**ev, "ids": {theirs: f"{model.num(theirs):016x}"}}
            )])
            real: Callable[[Exception], bool] = index._is_busy

            def busy(err: Exception) -> bool:
                """The other program ends once somebody has met its lock."""
                if frees and other.in_transaction:
                    other.execute("ROLLBACK")
                return real(err)

            with mock.patch.object(index, "WAIT_MAX_S", limit), mock.patch.object(
                index, "_is_busy", busy
            ):
                got: str = log(repo, "while the index is busy")
            assert model.num(got) == model.num(theirs) + 1, (limit, got, theirs)
            other.close()
            assert got in store.load(repo)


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
        assert parts.projects(week.read_bytes()) == [PROJECT]
        foreign: bytes = parts.head("0" * 16, week.relative_to(
            repo / parts.DIR_REL).as_posix()) + b"{}\n"
        week.write_bytes(foreign)
        undone: list[bool] = []
        try:
            store.append(repo, lambda _: [model.make_event("lead", "add", "T-9", {
                "type": "task", "title": "x", "status": "open",
            })], lambda: undone.append(True))
        except model.LedgerError as err:
            assert "another project" in str(err) and "nothing was written" in str(err)
        else:
            raise AssertionError("written into another project's file")
        assert undone and week.read_bytes() == foreign


def test_all_lines_of_a_write_or_none() -> None:
    """R9: the disk is full at the second of two files; the first is as it was."""
    with project() as repo:
        log(repo, "first", "2026-12-22T10:00:00+01:00")
        before: dict[str, bytes] = {k: v for k, v in weeks(repo).items() if v}
        real: Callable[[BinaryIO, bytes], None] = store.write_whole
        calls: list[int] = []

        def full(fh: BinaryIO, data: bytes) -> None:
            """The second write fails."""
            calls.append(1)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            real(fh, data)

        new: list[model.Event] = [
            {**model.make_event("lead", "add", f"T-{n}", {
                "type": "task", "title": "x", "status": "open",
            }), "ts": f"2026-12-{day}T10:00:00+01:00"}
            for n, day in ((2, 23), (3, 30))
        ]
        with mock.patch.object(store, "write_whole", full):
            try:
                store.append(repo, lambda _: new)
            except model.LedgerError as err:
                assert "nothing was written" in str(err)
            else:
                raise AssertionError("no error")
        assert len(calls) == 2
        assert {k: v for k, v in weeks(repo).items() if v} == before
        assert titles(repo) == ["first"]


def test_a_file_replaced_during_the_write() -> None:
    """R9: a sync service puts another file in the place of the one rk writes into; and
    git does it when the write is over."""
    with project() as repo:
        log(repo, "first")
        week: Path = now_file(repo)
        before: bytes = week.read_bytes()
        real: Callable[[BinaryIO, bytes], None] = store.write_whole

        def replaced(fh: BinaryIO, data: bytes) -> None:
            """The other file comes right after the first write."""
            real(fh, data)
            done.append(1)
            if len(done) == 1 and os.name != "nt":  # there nobody replaces an open file
                side: Path = week.with_name(".tmp")
                side.write_bytes(before)
                os.replace(side, week)

        done: list[int] = []
        with mock.patch.object(store, "write_whole", replaced):
            log(repo, "in a replaced file")
        assert len(done) == (1 if os.name == "nt" else 2)
        assert titles(repo) == ["first", "in a replaced file"]
        whole: bytes = week.read_bytes()
        week.write_bytes(before)
        store._make_sure(repo, whole[len(before):], time.monotonic() + 5)
        assert week.read_bytes() == whole


def test_an_error_after_the_write() -> None:
    """R8: the command does not fail, says that the change is in the ledger, and the
    next one reads it."""
    with project() as repo:
        log(repo, "first")
        real: Callable[[Path], sqlite3.Connection] = index.awaited
        calls: list[int] = []

        def fails(at: Path) -> sqlite3.Connection:
            """The index can be read before the write, not after it."""
            calls.append(1)
            if len(calls) == 2:
                raise sqlite3.OperationalError("disk I/O error")
            return real(at)

        said: io.StringIO = io.StringIO()
        with mock.patch.object(index, "awaited", fails):
            with contextlib.redirect_stderr(said):
                assert log(repo, "index cannot be written") == "T-2"
        assert "the change is in the ledger" in said.getvalue(), said.getvalue()
        assert titles(repo) == ["first", "index cannot be written"]


def test_a_command_ends_a_number_used_twice() -> None:
    """The entry added later gets the next free number, by a reader and by a writer; the
    receipt names it once. Without rk around it the double number is an error."""
    for n, use in enumerate((titles, lambda repo: log(repo, "new"))):
        with project() as repo:
            for k, uid in enumerate(("a" * 16, "b" * 16)):
                book.write_lines(repo, [parts.summed({
                    "ts": f"2026-12-22T10:00:0{k}+01:00", "who": "lead", "ev": "add",
                    "id": "T-4", "ids": {"T-4": uid},
                    "f": {"type": "task", "title": f"of {uid[0]}", "status": "open"},
                })])
            try:
                store.load(repo)
            except model.DuplicateId:
                pass
            else:
                raise AssertionError("two entries have one number")
            with repairing():
                use(repo)
                said: list[str] = store.REPAIRS.take()
            assert len(said) == 1 and '"of b"' in said[0] and "T-5" in said[0], said
            state: model.State = store.load(repo)
            assert [state[x].title for x in ("T-4", "T-5")] == ["of a", "of b"]
            assert len(state) == 2 + n, list(state)


def hook_says(repo: Path, *argv: str) -> str:
    """What `rk session-start` or `rk pointers` prints, for the prompt "rk list"."""
    out: io.StringIO = io.StringIO()
    typed: mock.Mock = mock.Mock(buffer=io.BytesIO(b"what did we decide on gamma"))
    with mock.patch.object(sys, "stdin", typed), contextlib.redirect_stdout(out):
        assert start_text.main(
            [*argv, "--repo", str(repo)], lambda words, _: (0, rk(repo, *words))
        ) == 0
    return out.getvalue()


def test_hooks_do_not_build_the_index() -> None:
    """R7: without an index a prompt gets one line, a question to the user and an edit
    get none, and none of them builds one; a session start does, up to a size. None of
    them ends a double number, which would write into the ledger."""
    with project(sample()) as repo, mock.patch.dict(
        os.environ, {"RK_SESSION_ID": "one-session"}
    ):
        for kind, want in (("prompt", start_text.NOT_BUILT + "\n"), ("ask", ""),
                           ("file", "")):
            assert hook_says(repo, "pointers", "--kind", kind) == want, kind
            assert not index.is_built(repo, PROJECT), kind
        with mock.patch.object(start_text, "BUILD_MAX", 10):
            assert hook_says(repo, "session-start") == start_text.NOT_BUILT + "\n"
        assert not index.is_built(repo, PROJECT)
        assert start_text.NOT_BUILT not in hook_says(repo, "session-start")
        assert index.is_built(repo, PROJECT)
        assert start_text.NOT_BUILT not in hook_says(
            repo, "pointers", "--kind", "prompt"
        )
        for uid in ("a" * 16, "b" * 16):
            book.write_lines(repo, [parts.summed({
                "ts": f"2027-01-02T10:00:0{'ab'.index(uid[0])}+01:00", "who": "lead",
                "ev": "add", "id": "T-900", "ids": {"T-900": uid},
                "f": {"type": "task", "title": uid[0], "status": "open"},
            })])
        before: dict[str, bytes] = weeks(repo)
        with repairing():
            for kind in ("prompt", "ask", "file"):
                store.REPAIRS.start()  # as rk does before each command
                hook_says(repo, "pointers", "--kind", kind)
                assert weeks(repo) == before, kind


def rk_said(repo: Path, *command: str) -> str:
    """What one rk command prints for the user, on both ways."""
    out: io.StringIO = io.StringIO()
    argv: list[str] = ["rk", *command, "--repo", str(repo)]
    with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(out):
        with contextlib.redirect_stderr(out):
            rk_cli.main()
    return out.getvalue()


def test_show_an_entry_twice_and_a_number_it_lost() -> None:
    """An id that is asked for twice stops nothing, and rk show names the entry that had
    the number before."""
    day: str = "2026-12-21T10:0"
    one, two = "1" * 16, "2" * 16
    made: list[tuple[str, str, Line, dict[str, str]]] = [
        ("add", "T-1", {"type": "task", "title": "first", "status": "open"}, {}),
        ("add", "T-1", {"type": "task", "title": "second", "status": "open"}, {}),
        ("renumber", "T-1", {"to": "T-2"}, {"T-2": two}),
    ]
    lines: list[str] = [
        parts.summed({
            "ts": f"{day}{n}:00+01:00", "who": "lead", "ev": ev, "id": eid, "f": f,
            "ids": {**ids, eid: one if n == 0 else two},
        }).decode("ascii") for n, (ev, eid, f, ids) in enumerate(made)
    ]
    with project(lines) as repo:
        said: str = rk_said(repo, "show", "T-1", "T-1")
        assert "duplicate" not in said and "title: first" in said, said
        assert "also T-1 until" in said and "T-2 second" in said, said


def late_lines() -> list[str]:
    """A task and a stage with several changes that are older than their add; those of one
    entry stand the later one first."""
    return [
        test_story.ev("2026-12-15T09:00", "set", "T-1", status="done"),
        test_story.ev("2026-12-14T09:00", "set", "T-1", status="running"),
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.add("2026-12-21T10:01", "S-1", "stage", "s", "open", ""),
        test_story.ev("2026-12-17T09:00", "set", "S-1", status="open", note="later"),
        test_story.ev("2026-12-16T09:00", "set", "S-1", status="done", note="before"),
        test_story.ev("2026-12-22T09:00", "set", "T-1", note="n"),
    ]


def test_changes_older_than_their_add_count_by_their_time() -> None:
    """In both forms alike, wherever they stand in the file."""
    made: list[str] = late_lines()
    with project(old_lines(*made)) as repo:
        got: dict[str, Line] = entries(repo)
        assert (got["T-1"]["status"], got["S-1"]["note"]) == ("done", "later"), got
        for lines in (made, made[::-1]):
            assert got == fold_old("\n".join(lines).encode("utf-8"))


def test_the_log_of_changes_older_than_their_add() -> None:
    """Each line of the viewer's log stands under its own day, and the status of an entry
    has the time of the line that gave it."""
    with project(old_lines(*late_lines())) as repo:
        with contextlib.closing(index.exact(repo)) as con:
            told: list[Line] = viewer_entries.log(
                con, repo, viewer_entries.Piece(frozenset(), 0, 99, True)
            )["events"]
            assert len(told) == 7 and all(
                str(x["ts"])[:10] == x["day"] for x in told
            ), told
            led: data.Ledger = data.Ledger(con)
            assert led.ended["T-1"]["ts"].startswith("2026-12-15"), led.ended
            assert [v["ev"] for v in led.of["S-1"]] == ["add", "set", "set"]


def test_the_release_that_a_late_change_marked() -> None:
    """A release is of the moment when its entry was done, also when the mark is older
    than the add; what was finished later by its own late line came after it."""
    made: list[str] = [
        test_story.ev("2026-12-14T09:00", "set", "T-1", milestone="0.1"),
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "done", ""),
        test_story.ev("2026-12-15T09:00", "set", "T-2", status="done"),
        test_story.add("2026-12-22T10:00", "T-2", "task", "u", "open", ""),
    ]
    with project(old_lines(*made)) as repo:
        with contextlib.closing(index.exact(repo)) as con:
            story: data.story.shapes.Story = data.build(con)
            assert story["releases"][0]["date"] == "2026-12-21", story["releases"]
            assert story["since_release"]["done"] == 1, story["since_release"]


def test_the_day_a_stage_ended_by_a_late_change() -> None:
    """rk trace names the day of the change that gave the stage its status, also when it
    is older than the add, which had ended the stage already."""
    with project(old_lines(
        test_story.add("2026-12-21T10:00", "S-1", "stage", "s", "done", ""),
        test_story.ev("2026-12-15T09:00", "set", "S-1", status="dropped"),
        test_story.add("2026-12-21T10:01", "T-1", "task", "t", "open", "S-1"),
    )) as repo:
        head: Line = json.loads(rk_said(repo, "trace", "T-1", "--json"))["head"]
        assert head["stage"] == {
            "id": "S-1", "status": "dropped", "closed": "2026-12-15"}, head


def test_damage_that_comes_back_is_told_again() -> None:
    """Damage is told once, and once more when it was gone in between; rk doctor lists it
    as long as it lasts."""
    with project(old_lines(
        test_story.add("2026-12-21T10:00", "T-1", "task", "t", "open", ""),
        test_story.add("2026-12-28T10:00", "T-2", "task", "u", "open", ""),
    )) as repo:
        path: Path = repo / parts.DIR_REL / "2026/12-W52-ledger.jsonl"
        good: bytes = path.read_bytes()
        for _ in range(2):
            assert "gone" not in rk_said(repo, "list")
            path.unlink()
            assert "gone (T-1)" in rk_said(repo, "list")
            assert "gone" not in rk_said(repo, "list")
            for _ in range(2):
                assert "gone (T-1)" in rk_said(repo, "doctor")
            path.write_bytes(good)
        assert "gone" not in rk_said(repo, "doctor")


def test_doctor_does_not_blame_the_index_of_weekly_files() -> None:
    """Two computers gave one entry two numbers in one second: the text and the index may
    show another one of the two (core/book.py), and no index built anew ends that."""
    differ: int = 0
    for n in range(8):
        uid: str = f"{n:016x}"
        lines: list[str] = [parts.summed({
            "ts": f"2026-12-21T10:0{at}:00+01:00", "who": who, "ev": ev, "id": "T-1",
            "f": f, "ids": {**({str(f["to"]): uid} if at else {}), "T-1": uid},
        }).decode("ascii") for at, who, ev, f in (
            (0, "lead", "add", {"type": "task", "title": "t", "status": "open"}),
            (1, "a", "renumber", {"to": "T-2"}), (1, "b", "renumber", {"to": "T-3"}),
        )]
        with project(lines) as repo:
            differ += list(entries(repo)) != list(model.fold(store.read_events(repo)))
            assert "the index says" not in rk_said(repo, "doctor"), n
    assert differ, "no such case among them"


def test_the_place_of_a_line_that_moved_meanwhile() -> None:
    """A line whose number is another one by now has no place, and stops nothing."""
    with project(sample()) as repo, contextlib.closing(index.exact(repo)) as con:
        (line,) = con.execute("SELECT max(line) FROM lines").fetchone()
        assert list(partsindex.places_of(con, [line, line + 1])) == [line]


def without(repo: Path, table: str) -> None:
    """Takes `table` out of the index of `repo`, which is up to the ledger."""
    with contextlib.closing(index.open_index(repo)) as con:
        con.execute(f"DROP TABLE {table}")


def test_a_broken_index_ends_in_no_traceback() -> None:
    """The look for news after a command says nothing of it, whether the command had its
    answer or named the index itself; rk story, rk trace and a brief name the reason."""
    with project(sample()) as repo:
        without(repo, "bad")
        assert "T-1" in rk_said(repo, "list", "--all", "--limit", "0")
        for table, *command in (
            ("links", "show", "T-1"), ("events", "story"), ("files", "trace", "T-1"),
        ):
            without(repo, table)
            said: str = rk_said(repo, *command)
            assert said.count("error: the index: no such table") == 1, (command, said)
        try:
            brief._show(repo, "T-1")
        except model.LedgerError as err:
            assert "no such table" in str(err), err
        else:
            raise AssertionError("rk show did not fail")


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
