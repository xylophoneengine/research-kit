"""The entries of the ledger, fetched from its index one by one.

A part of the ledger store: __init__.py lists all of them.

`core.store.load` gives a `Book`: `book[id]` and `id in book` read one row, `values()`
reads every entry. Who needs only some of them says which: `some(state, STAGES)` holds
the open stages only. Nothing here writes a line of the ledger.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import sys
from collections.abc import ItemsView, Iterable, Iterator, ValuesView
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search

if TYPE_CHECKING:  # a command that only folds lines does without the module
    import sqlite3

# conditions for `some`, in SQL over the columns of `entries`; they may let through more
# than is asked for, and who asks looks at each entry again
STAGES: str = "type = 'stage' AND status = 'open'"
# what the open list, STATUS.md and the queue of the stages can show
SHOWN: str = "status IN ('open', 'running', 'staged', 'planned', 'shelved')"
LAST_DECISIONS: str = (  # those that STATUS.md names
    "rid IN (SELECT rid FROM entries WHERE inforce = 1 "
    "ORDER BY first_line DESC LIMIT 5)"
)


# ---- the entries as a mapping -------------------------------------------------------


class Source:
    """The index a book reads from, as it was when the book was opened. A book and its
    parts share it, so that an entry is read once and is the same object in all."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Takes over `con`, whose transaction keeps the rows as they are."""
        self.con: sqlite3.Connection = con
        self.seen: dict[str, core.model.Entry] = {}
        self.places: dict[int, int] = search.index.places(con)

    def __del__(self) -> None:
        """Closes the index file: Windows deletes none that is open."""
        self.con.close()

    def entry(self, row: sqlite3.Row) -> core.model.Entry:
        """The entry of a row with `id` and `json`, its lines as the file has them."""
        e: core.model.Entry | None = self.seen.get(row["id"])
        if e is None:
            e = core.model.Entry(**json.loads(row["json"]))
            e.lines = [self.places.get(n, n) for n in e.lines]
            self.seen[e.id] = e
        return e


class Book(core.model.State):
    """The entries as `core.model.fold` gives them, in the same order. Its `values()`
    are those of the condition `where`, while `[id]` reaches every entry."""

    def __init__(self, source: Source, where: str = "1") -> None:
        """Reads nothing yet."""
        self.source: Source = source
        self.where: str = where
        self._all: dict[str, core.model.Entry] | None = None

    def part(self, where: str) -> Book:
        """A book whose `values()` are the entries of the SQL condition `where`."""
        return Book(self.source, where)

    def _rows(self, columns: str) -> list[sqlite3.Row]:
        """`columns` of the entries of this part, in the order they were added."""
        return self.source.con.execute(
            f"SELECT {columns} FROM entries WHERE {self.where} ORDER BY first_line"
        ).fetchall()

    def _entries(self) -> dict[str, core.model.Entry]:
        """Every entry of this part by its id, read once."""
        if self._all is None:
            self._all = {
                r["id"]: self.source.entry(r) for r in self._rows("id, json")
            }
        return self._all

    def __getitem__(self, eid: str) -> core.model.Entry:
        """The entry `eid`; KeyError when there is none."""
        if eid in self.source.seen:
            return self.source.seen[eid]
        row: sqlite3.Row | None = self._row("id, json", eid)
        if row is None:
            raise KeyError(eid)
        return self.source.entry(row)

    def __contains__(self, eid: object) -> bool:
        """Whether the ledger has the entry `eid`, in this part or not."""
        return eid in self.source.seen or self._row("id", eid) is not None

    def _row(self, columns: str, eid: object) -> sqlite3.Row | None:
        """`columns` of the entry `eid`. What is no id, as a label, is not asked for: it
        may hold what SQLite takes for no text."""
        if not isinstance(eid, str) or not ledger.constants.ID_RE.match(eid):
            return None
        return self.source.con.execute(
            f"SELECT {columns} FROM entries WHERE id = ?", (eid,)
        ).fetchone()

    def __iter__(self) -> Iterator[str]:
        """The ids of this part; reads no entry."""
        return iter([r["id"] for r in self._rows("id")])

    def __len__(self) -> int:
        """How many entries this part has."""
        return self._rows("count(*) AS n")[0]["n"]

    def values(self) -> ValuesView[core.model.Entry]:
        """The entries of this part."""
        return self._entries().values()

    def items(self) -> ItemsView[str, core.model.Entry]:
        """The entries of this part with their ids."""
        return self._entries().items()

    def top_number(self, prefix: str) -> int:
        """The highest number of an entry whose id has `prefix`, 0 without one."""
        row: sqlite3.Row | None = self.source.con.execute(
            "SELECT id FROM entries WHERE prefix = ? ORDER BY num DESC LIMIT 1",
            (prefix,),
        ).fetchone()
        return 0 if row is None else core.model.num(row["id"])

    def uid(self, eid: str) -> str:
        """The fixed id of the entry `eid`; KeyError when there is none."""
        row: sqlite3.Row | None = self._row("uid", eid)
        if row is None:
            raise KeyError(eid)
        return row["uid"]

    def id_of(self, uid: str) -> str:
        """The number that the entry with the fixed id `uid` has now; "" without one."""
        row: sqlite3.Row | None = self.source.con.execute(
            "SELECT id FROM entries WHERE uid = ?", (uid,)
        ).fetchone()
        return "" if row is None else row["id"]


class Layer(core.model.Folding):
    """Changes on top of a book that are not written; the book stays as it is. A part
    holds every changed entry, whatever its condition says."""

    def __init__(
        self, below: Book, over: dict[str, core.model.Entry] | None = None
    ) -> None:
        """`over`: the changes, shared by a layer and its parts."""
        self.below: Book = below
        self.over: dict[str, core.model.Entry] = {} if over is None else over

    def part(self, where: str) -> Layer:
        """This layer with only the entries of the SQL condition `where` below it."""
        return Layer(self.below.part(where), self.over)

    def __getitem__(self, eid: str) -> core.model.Entry:
        """The entry `eid` as changed, else as it is in the book."""
        return self.over[eid] if eid in self.over else self.below[eid]

    def __setitem__(self, eid: str, e: core.model.Entry) -> None:
        """Puts `e` on top."""
        self.over[eid] = e

    def __delitem__(self, eid: str) -> None:
        """Refused: no line of the ledger takes an entry away."""
        raise TypeError(f"{eid}: an entry of the ledger is never deleted")

    def __contains__(self, eid: object) -> bool:
        """Whether there is an entry `eid`, in this part or not."""
        return eid in self.over or eid in self.below

    def __iter__(self) -> Iterator[str]:
        """The ids of the book, then the new ones."""
        return iter(dict.fromkeys([*self.below, *self.over]))

    def __len__(self) -> int:
        """How many entries there are."""
        return len(list(iter(self)))

    def _entries(self) -> dict[str, core.model.Entry]:
        """Every entry by its id, as changed."""
        return {**dict(self.below.items()), **self.over}

    def values(self) -> ValuesView[core.model.Entry]:
        """The entries, read in one go and not one by one."""
        return self._entries().values()

    def items(self) -> ItemsView[str, core.model.Entry]:
        """The entries with their ids, read in one go."""
        return self._entries().items()


def layer(state: core.model.State) -> core.model.Folding:
    """`state` to put changes on, which `state` itself does not get."""
    return Layer(state) if isinstance(state, Book) else dict(state)


def some(state: core.model.State, where: str) -> core.model.State:
    """`state` with only the entries of the SQL condition `where`; all of them when it
    was folded from the lines, so who asks looks at each entry again."""
    return state.part(where) if isinstance(state, (Book, Layer)) else state


def text(x: str) -> str:
    """`x` as a text in an SQL condition. Written as bytes, so that no quote in it ends
    it; a half character becomes a ?, as in every entry (`core.model.readable`)."""
    return f"CAST(x'{x.encode('utf-8', 'replace').hex()}' AS TEXT)"


def opened(repo: Path) -> Book | None:
    """The entries of `repo` out of its index; None when the index does not hold the
    ledger as it is now (`search.index.up_to_date`): then the lines must be folded."""
    con: sqlite3.Connection | None = search.index.up_to_date(repo)
    return None if con is None else Book(Source(con))


# ---- the fixed id of an entry, and its lines ----------------------------------------


def uids(raw: bytes, events: list[core.model.Line]) -> dict[str, str]:
    """The fixed id of each entry that the ledger lines `raw` add, by its number of now.
    `events` are those lines as `core.store.parse` gives them. The id is made of the
    line as it stands in the file, where a moved entry has its old number."""
    lines: list[bytes] = raw.removeprefix(core.parts.BOM).split(b"\n")
    return {
        str(ev["id"]): _uid(json.loads(lines[n - 1].strip()))
        for n, ev in events if ev["ev"] == "add"
    }


def _uid(add: core.model.Event) -> str:
    """The fixed id of the entry that the line `add` made: the one it says itself, as
    every line does that was written into weekly files."""
    return core.parts.line_ids(add).get(str(add["id"])) or core.parts.old_id(add)


def _uids_of(repo: Path) -> dict[str, str]:
    """The fixed id of every entry of `repo`, worked out from the file."""
    raw: bytes = core.store.read_file(repo)[0]
    return uids(raw, core.store.parse(raw))


def uid_of(repo: Path, state: core.model.State, eid: str) -> str:
    """The fixed id of the entry `eid` of `state`: the same on every computer and for
    ever, while the number may change. KeyError when there is no such entry."""
    return state.uid(eid) if isinstance(state, Book) else _uids_of(repo)[eid]


def entry_of(repo: Path, state: core.model.State, uid: str) -> str:
    """The number that the entry with the fixed id `uid` has now; "" when no entry has
    that id."""
    if isinstance(state, Book):
        return state.id_of(uid)
    return next((eid for eid, x in _uids_of(repo).items() if x == uid), "")


def lines_of(repo: Path, ids: Iterable[str]) -> dict[str, list[core.model.Line]]:
    """The lines about each entry of `ids`, in the order of their times. For all of
    them at once, as each call reads the whole ledger or opens the index."""
    found: dict[str, list[core.model.Line]] = {eid: [] for eid in ids}
    if core.store.weekly(repo) is not None:
        with contextlib.closing(search.index.exact(repo)) as con:
            return search.partsindex.lines_of(con, repo, found)
    for n, ev in core.store.read_events(repo):
        if (eid := str(ev["id"])) in found:
            found[eid].append((n, ev))
    return found


def places_of(repo: Path, numbers: Iterable[int]) -> dict[int, str]:
    """Where a person finds the lines `numbers` of weekly files, each as
    "2026/12-W52-ledger.jsonl:17"."""
    with contextlib.closing(search.index.exact(repo)) as con:
        return search.partsindex.places_of(con, numbers)


# ---- weekly files as one ledger of the old form -------------------------------------


def old_form(repo: Path) -> tuple[list[tuple[int, bytes]], int]:
    """(the weekly ledger of `repo` as lines of the old form, each with its number in
    the index; the time of the last change of a file in ns)."""
    with contextlib.closing(search.index.exact(repo)) as con:
        rows: list[tuple[int, bytes]] = search.partsindex.counted(con, repo)
        moves: search.partsindex.Moves = search.partsindex.moved(con)
        changed: int = con.execute(
            "SELECT coalesce(max(mtime), 0) FROM parts"
        ).fetchone()[0]
    return _OldForm(rows, moves).lines(), changed


class _New(NamedTuple):
    """A line of a weekly file."""

    n: int  # its number in the index
    ev: core.model.Event
    uid: str  # the entry it is about
    before: bytes  # the line as it was in the old form; b"" for one written since

    @classmethod
    def read(cls, n: int, line: bytes) -> _New:
        """The line `line`, which has the number `n`."""
        ev: core.model.Event = json.loads(line)
        before: bytes = core.parts.without_ids(line)
        uid: str = core.parts.line_ids(ev)[str(ev["id"])]
        return cls(n, ev, uid, b"" if before == line else before)


class _OldForm:
    """Lines of weekly files as an old ledger with the same entries. A line from before
    the move comes back letter for letter. One written since gets the numbers of now,
    the whole values, the `on` and the line keys that the old form needs, and keeps its
    `ids`, so that its entry has the same fixed id for ever. So does an old line that
    uses a number which no line gives any more: that one was in a file that is lost."""

    # Known limit: when two computers gave one entry two new numbers in the same second,
    # the text may show the other of the two than the index: the old form decides by the
    # keys of its own lines, which nobody knows before the text is written.

    def __init__(
        self, rows: list[tuple[int, bytes]], moves: search.partsindex.Moves
    ) -> None:
        """`rows`: all lines that count, in their order; `moves`: `partsindex.moved`."""
        self.rows: list[_New] = [_New.read(n, line) for n, line in rows]
        self.adds: dict[str, _New] = {
            x.uid: x for x in self.rows if x.ev["ev"] == "add"
        }
        self.had: dict[str, list[str]] = {  # entry -> its numbers, the lowest first
            uid: [str(x.ev["id"])] for uid, x in self.adds.items()
        }
        for uid in moves.keys() & self.adds.keys():
            numbers: list[str] = [moves[uid].now, *moves[uid].was.split(", ")]
            self.had[uid] = sorted(numbers, key=core.model.num)
        self.now: dict[str, str] = {  # also of entries whose add is lost
            **{uid: had[0] for uid, had in self.had.items()},
            **{uid: x.now for uid, x in moves.items()},
        }
        self.entry: dict[str, str] = {self.now[uid]: uid for uid in self.adds}
        # entries whose old add does not say any more which entry it made: it has a
        # number that no line moves, or somebody changed it by hand
        self.lost: set[str] = {
            uid for uid, x in self.adds.items() if x.ev["id"] not in self.had[uid]
            or x.before and core.model.line_key(json.loads(x.before)) != uid
        }
        self.keys: dict[str, str] = {}  # entry -> line_key of its add
        self.keys = {
            uid: core.model.line_key(json.loads(self._line(x, _blank())))
            for uid, x in self.adds.items()
        }

    def lines(self) -> list[tuple[int, bytes]]:
        """(number in the index, line) of each. A line older than the add of its entry
        comes right after it, as it counts."""
        out: list[tuple[int, bytes]] = []
        state: dict[str, core.model.Entry] = {}
        for x in sorted(self.rows, key=self._order):
            out.append((x.n, self._line(x, state.setdefault(x.uid, _blank()))))
        return out

    def _order(self, x: _New) -> tuple[int, bool]:
        """Where the line counts."""
        add: int = self.adds[x.uid].n
        return max(x.n, add), x.n != add

    def _stays(self, x: _New) -> bool:
        """The line is from before the move, and the old form still reads it right."""
        return bool(x.before) and all(
            number in self.had[uid] and uid not in self.lost
            if uid in self.had else number == self.now.get(uid, number)
            for number, uid in core.parts.line_ids(x.ev).items()
        )

    def _line(self, x: _New, e: core.model.Entry) -> bytes:
        """The line `x` in the old form. `e`, its entry as it is before the line, gets
        what the line changes."""
        now: dict[str, str] = {
            number: self.now[uid]
            for number, uid in core.parts.line_ids(x.ev).items() if uid in self.now
        }
        ev: core.model.Event = search.partsindex.under(x.ev, now)
        f: dict[str, object] = core.parts.whole(ev, e)
        if ev["ev"] in ("add", "set"):
            core.model.apply_fields(e, f, x.n)
        if self._stays(x):
            return x.before
        own: str = self.now[x.uid]
        if x.ev["ev"] == "renumber":
            own = str(x.ev["id"])
            f = {**f, "lines": [self.keys[x.uid], *self._without_on(x)]}
        elif x.ev["ev"] == "add":
            had: list[str] = self.had[x.uid]
            own = str(x.ev["id"]) if x.ev["id"] in had else had[0]
        return self._as_old({**ev, "id": own, "f": f}, x.uid)

    def _as_old(self, ev: core.model.Event, uid: str) -> bytes:
        """The line `ev` about the entry `uid`, its fields as the old form has them. Its
        `ids` do not come last: nobody takes it for a line from before the move."""
        named: dict[str, str] = {
            i: self.entry[i] for i in core.clashes.named_ids(ev) if i in self.entry
        }
        named[str(ev["id"])] = uid
        first: tuple[str, ...] = ("ts", "who", "ev", "id")
        gone: tuple[str, ...] = ("ids", "more", "less", "on", "sum")
        line: core.model.Event = {k: ev[k] for k in first}
        line["ids"] = named
        line.update((k, v) for k, v in ev.items() if k not in first + gone)
        on: dict[str, str] = {
            i: self.keys.get(u, "")[:ledger.constants.ON_HEX]
            for i, u in named.items() if (ev["ev"], ev["id"]) != ("add", i)
        }
        if on and ev["ev"] != "renumber":
            line["on"] = on
        return json.dumps(line).encode("ascii")

    def _without_on(self, move: _New) -> list[str]:
        """The line keys of the old lines that mean the entry which `move` gives another
        number and, being older than `on`, do not say so."""
        number: str = str(move.ev["id"])
        own: tuple[tuple[str, str], ...] = (("add", number), ("renumber", number))
        return [
            core.model.line_key(json.loads(x.before)) for x in self.rows
            if x.before and core.parts.line_ids(x.ev).get(number) == move.uid
            and number not in core.clashes.on_field(x.ev)
            and (x.ev["ev"], x.ev["id"]) not in own
        ]


def _blank() -> core.model.Entry:
    """An entry without a value."""
    return core.model.Entry("", "", "", "", "", "", "", [], [], "", "", {}, [])


# ---- writing into weekly files; all of it under the ledger's lock --------------------


def current(repo: Path) -> Book:
    """The entries as the files are now, out of an index that holds every line. Under rk
    a number that two entries have is repaired first."""
    try:
        return Book(Source(search.index.awaited(repo)))
    except search.partsindex.Doubles:
        if not core.store.REPAIRS.on:
            raise
    core.store.REPAIRS.keep(repair(repo, "rk"))
    return Book(Source(search.index.awaited(repo)))


def repair(repo: Path, who: str) -> list[str]:
    """Gives each entry a number of its own where two computers used one twice, by lines
    of `who`; a receipt for each entry that moved."""
    said: list[str] = []
    for _ in range(search.index.TRIES):  # a repair may meet the one of a third computer
        try:
            state: Book = Book(Source(search.index.awaited(repo)))
        except search.partsindex.Doubles as double:
            write_lines(repo, [
                core.parts.summed({
                    **core.model.make_event(who, "renumber", x.old, {"to": x.new}),
                    "ids": {x.old: x.uid, x.new: x.uid},
                })
                for x in double.moves
            ])
            said += [
                core.clashes.moved_line([x.old], x.title, x.new) for x in double.moves
            ]
            continue
        if said:
            core.status.write_status(repo, state, after_write=True)
        return said
    raise core.model.LedgerError(
        f"{core.parts.DIR_REL}: a number that two entries have could not be repaired; "
        "run the command again"
    )


def ready(state: Book, new: list[core.model.Event]) -> tuple[list[bytes], Layer]:
    """(the lines `new` as they are written, the entries after them). Each says which
    entries it means by their fixed ids, and is not dated before the last change of its
    entry. Refuses one that does not fit the entries `state`."""
    made: dict[str, str] = {
        str(ev["id"]): secrets.token_hex(8) for ev in new if ev["ev"] == "add"
    }
    for ev in new:
        core.model.refuse_half(ev)
        ev["ids"] = {
            x: made.get(x) or state.uid(x)
            for x in core.clashes.named_ids(ev) if x in made or x in state
        }
    core.store.dated(new, state, lambda ev: search.partsindex.holds(
        state.source.con, core.parts.summed(ev)
    ))
    after: Layer = Layer(state)
    changed: list[core.model.Entry] = [
        state[eid] for eid in {str(ev["id"]) for ev in new} if eid in state
    ]
    if any(ev["ev"] == "claim" for ev in new):  # it ends the one on another stage
        changed += state.part(STAGES).values()
    for e in changed:  # `state` stays as it is
        after[e.id] = replace(e, extra=dict(e.extra), lines=list(e.lines))
    core.model.fold_as_given([(0, ev) for ev in new], after.part(STAGES))
    return [core.parts.summed(ev) for ev in new], after


def reopened(repo: Path, before: Book, after: Layer) -> core.model.State:
    """The entries after a write, out of the index; `after` when the index cannot take
    the new lines in now. That is a warning and no error: a command that fails is run
    again, and its entry would be there twice."""
    con: sqlite3.Connection = before.source.con
    if con.in_transaction and _keeps_writers_out(con):
        con.execute("COMMIT")
    try:
        state: Book = Book(Source(search.index.awaited(repo)))
        core.status.write_status(repo, state, after_write=True)
    except Exception as err:  # noqa: BLE001 - whatever it is, the lines are written
        print(
            "warning: the change is in the ledger, but rk cannot read it again "
            f"({err}). Do not repeat the command: the next one puts that right, and "
            f"{ledger.constants.STATUS_REL} too",
            file=sys.stderr,
        )
        return after
    return state


def _keeps_writers_out(con: sqlite3.Connection) -> bool:
    """Whether a reader of the index file keeps others from writing it: so where SQLite
    has no write-ahead log, as on a network drive."""
    return con.execute("PRAGMA journal_mode").fetchone()[0] != "wal"


def write_lines(repo: Path, lines: list[bytes]) -> bool:
    """Puts each line behind the file of its week, by the date written in it; all of
    them, or none and the error. False when a file is replaced again and again
    meanwhile, so that rk cannot tell whether they are in it."""
    project: str = _project(repo)
    weeks: dict[str, list[bytes]] = {}
    for line in lines:
        weeks.setdefault(core.parts.week_name(json.loads(line)["ts"]), []).append(line)
    with contextlib.ExitStack() as files:
        sizes: list[tuple[BinaryIO, int]] = []
        try:
            for name, own in sorted(weeks.items()):
                path: Path = repo / core.parts.DIR_REL / name
                path.parent.mkdir(parents=True, exist_ok=True)
                fh: BinaryIO = files.enter_context(path.open("ab+"))
                sizes.append((fh, os.fstat(fh.fileno()).st_size))
                _put(fh, name, project, own)
        except BaseException:
            for fh, size in sizes:
                os.ftruncate(fh.fileno(), size)
            raise
    return all(_stays(repo, name, own) for name, own in sorted(weeks.items()))


def _project(repo: Path) -> str:
    """The project of the weekly ledger of `repo`."""
    project: str | None = core.store.weekly(repo)
    if project is None:  # git has put a ledger of the old form in its place
        raise core.model.LedgerError(core.store.REPLACED)
    return project


def _put(fh: BinaryIO, name: str, project: str, lines: list[bytes]) -> None:
    """The lines `lines` behind the week's file `name`, open as `fh`: behind its first
    line, which a new or a damaged file gets, and never behind half a line."""
    data: bytes = b"\n".join(lines) + b"\n"
    first: bytes = core.parts.head(project, name)
    fh.seek(0)
    if fh.readline() != first:
        fh.seek(0)
        raw: bytes = fh.read()
        fault: core.parts.Fault | None = core.parts.fault(raw, project, name)
        if fault is not None and not fault.counts:
            raise core.model.LedgerError(
                f"{core.parts.DIR_REL}/{name}: {fault.why}: nothing was written; move "
                f"the file out of {core.parts.DIR_REL}/, then run the command again"
            )
        if project not in core.parts.projects(raw):
            data = first + data
    size: int = fh.seek(0, os.SEEK_END)
    if size:
        fh.seek(size - 1)
        if fh.read(1) != b"\n":  # the power went while a line was written
            data = b"\n" + data
    core.store.write_whole(fh, data)
    core.store.to_disk(fh)


def _stays(repo: Path, name: str, lines: list[bytes]) -> bool:
    """After a write: git or a sync service may have put another file in the place of
    the week's file `name`; those of `lines` that it lacks are written once more. False
    when that does not end."""
    path: Path = repo / core.parts.DIR_REL / name
    try:
        for _ in range(core.store.OPEN_TRIES):
            if not (gone := _missing(path, lines)):
                return True
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab+") as fh:
                _put(fh, name, _project(repo), gone)
    except (OSError, core.model.LedgerError):
        pass  # the caller says it, since the lines were written once
    return False


def _missing(path: Path, lines: list[bytes]) -> list[bytes]:
    """Those of `lines` that the week's file `path` does not hold."""
    try:
        have: set[bytes] = {x.strip() for x in path.read_bytes().split(b"\n")}
    except FileNotFoundError:
        have = set()
    return [x for x in lines if x not in have]


def put_back(repo: Path, lines: list[bytes]) -> bool:
    """Writes those of `lines` once more that git or a sync service has taken out by
    replacing their week's file; False when all of them are there."""
    folder: Path = repo / core.parts.DIR_REL
    gone: list[bytes] = [
        x for x in lines
        if _missing(folder / core.parts.week_name(json.loads(x)["ts"]), [x])
    ]
    if gone:
        write_lines(repo, gone)
    return bool(gone)
