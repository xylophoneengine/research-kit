"""The entries of the ledger, fetched from its index one by one.

A part of the ledger store: __init__.py lists all of them.

`core.store.load` gives a `Book`: `book[id]` and `id in book` read one row, `values()`
reads every entry. Who needs only some of them says which: `some(state, STAGES)` holds
the open stages only. Nothing here writes a line of the ledger.
"""

from __future__ import annotations

import json
from collections.abc import ItemsView, Iterable, Iterator, ValuesView
from pathlib import Path
from typing import TYPE_CHECKING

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
        str(ev["id"]): core.parts.old_id(json.loads(lines[n - 1].strip()))
        for n, ev in events if ev["ev"] == "add"
    }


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
    them at once, as each call reads the whole ledger."""
    found: dict[str, list[core.model.Line]] = {eid: [] for eid in ids}
    for n, ev in core.store.read_events(repo):
        if (eid := str(ev["id"])) in found:
            found[eid].append((n, ev))
    return found
