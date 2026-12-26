"""The entries of the ledger, fetched from the index one by one."""

from __future__ import annotations

import json
import sqlite3
from abc import abstractmethod
from collections.abc import ItemsView, Iterable, Iterator, ValuesView

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

# conditions for `some`, in SQL over the columns of `entries`; they may let through more
# than is asked for, and who asks looks at each entry again
STAGES: str = "type = 'stage' AND status = 'open'"

# what the open list, STATUS.md and the queue of the stages can show
SHOWN: str = "status IN ('open', 'running', 'staged', 'planned', 'shelved')"
LAST_DECISIONS: str = (  # those that STATUS.md names
    "rid IN (SELECT rid FROM entries WHERE inforce = 1 "
    "ORDER BY first_line DESC LIMIT 5)"
)

# what a "check again" mark can stand on (`core.entry_types.basis.is_live`)
LIVE: str = (
    "(inforce = 1 OR (type = 'task' AND status IN ('open', 'running', 'staged')))"
)

# the ids of what no longer counts, for a condition on `links`: with it a query of the
# marks passes over all that rests on decisions in force
GIVEN_UP: str = (
    "SELECT id FROM entries WHERE status IN ('dropped', 'shelved', 'superseded')"
)


# ---- the entries as a mapping -------------------------------------------------------
class Source:
    """The index a book reads from, as it was when the book was opened. A book and its
    parts share it, so that an entry is read once and is the same object in all."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Takes over `con`, whose transaction keeps the rows as they are."""
        self.con: sqlite3.Connection = con
        self.seen: dict[str, core.entry.Entry] = {}

    def __del__(self) -> None:
        """Closes the index file: Windows deletes none that is open, and a connection
        that is only dropped stays open until Python looks for cycles."""
        self.con.close()

    def entry(self, row: sqlite3.Row) -> core.entry.Entry:
        """The entry of a row with `id` and `json`."""
        e: core.entry.Entry | None = self.seen.get(row["id"])
        if e is None:
            e = core.entry.Entry(**json.loads(row["json"]))
            self.seen[e.id] = e
        return e


class Lent(Source):
    """An index that the caller opened and closes: `Book(Lent(con))` answers in the
    middle of a search."""

    def __del__(self) -> None:
        """Leaves it open."""


class _Parts(entry_types.questions.Answers):
    """The answers of a book and of a layer: each is a part of it, by a condition in
    SQL over the columns of `entries`."""

    @abstractmethod
    def part(self, where: str) -> core.entry.State:
        """The entries of the SQL condition `where`."""

    def _or_changed(self, column: str) -> str:
        """For a condition on the ids in `column`: also those of the changes that are
        not written, which the index does not know yet."""
        return ""

    def stages(self, *statuses: str) -> core.entry.State:
        """The stages, only those of `statuses` when some are given."""
        which: str = f" AND status IN ({_texts(statuses)})" if statuses else ""
        return self.part(f"type = 'stage'{which}")

    def pinned(self) -> core.entry.State:
        """The pinned entries."""
        return self.part("pin = 1")

    def named_like(self, ref: str) -> core.entry.State:
        """The entries with `ref` as a label, or as the title or code of a stage."""
        name, code = text(ref), text(f"{ref}-")
        return self.part(
            f"label = {name} OR (type = 'stage' AND "
            f"(title = {name} OR substr(title, 1, {len(ref) + 1}) = {code}))"
        )

    def resting_on_given_up(self, finished: bool) -> core.entry.State:
        """What rests on something that was given up: the finished tasks, or else the
        decisions in force and the open tasks."""
        which: str = "type = 'task' AND status = 'done'" if finished else LIVE
        return self.part(
            f"{which} AND id IN (SELECT src FROM links WHERE kind = 'rests_on' "
            f"AND (dst IN ({GIVEN_UP}){self._or_changed('dst')}))"
        )

    def repairing(self, debts: Iterable[str] | None) -> core.entry.State:
        """The tasks that say they repair one of `debts`, or any debt for None."""
        which: str = "" if debts is None else f" AND dst IN ({_texts(debts)})"
        # a changed entry that only now names a debt keeps its place among the tasks,
        # which the receipts name in this order
        return self.part(
            f"id IN (SELECT src FROM links WHERE kind = 'fixes'{which})"
            f"{self._or_changed('id')}"
        )


class Book(_Parts):
    """The entries as `core.entry_types.fold.fold` gives them, in the same order. Its
    `values()`
    are those of the condition `where`, while `[id]` reaches every entry."""

    def __init__(self, source: Source, where: str = "1") -> None:
        """Reads nothing yet."""
        self.source: Source = source
        self.where: str = where
        self._all: dict[str, core.entry.Entry] | None = None

    def part(self, where: str) -> Book:
        """A book whose `values()` are the entries of the SQL condition `where`."""
        return Book(self.source, where)

    def _rows(self, columns: str) -> list[sqlite3.Row]:
        """`columns` of the entries of this part, in the order they were added."""
        return self.source.con.execute(
            f"SELECT {columns} FROM entries WHERE {self.where} ORDER BY first_line"
        ).fetchall()

    def _entries(self) -> dict[str, core.entry.Entry]:
        """Every entry of this part by its id, read once."""
        if self._all is None:
            self._all = {
                r["id"]: self.source.entry(r) for r in self._rows("id, json")
            }
        return self._all

    def __getitem__(self, eid: str) -> core.entry.Entry:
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

    def values(self) -> ValuesView[core.entry.Entry]:
        """The entries of this part."""
        return self._entries().values()

    def items(self) -> ItemsView[str, core.entry.Entry]:
        """The entries of this part with their ids."""
        return self._entries().items()

    def top_number(self, prefix: str) -> int:
        """The highest number of an entry whose id has `prefix`, also of one that has no
        row now (`check.used_numbers`). 0 without one."""
        con: sqlite3.Connection = self.source.con
        top: int | None = con.execute(
            "SELECT max(num) FROM entries WHERE prefix = ?", (prefix,)
        ).fetchone()[0]
        return max([top or 0, *(
            core.change.num(x) for x in sqlite.check.used_numbers(con)
            if x.startswith(f"{prefix}-")
        )])

    def uid(self, eid: str) -> str:
        """The fixed id of the entry `eid`; KeyError when there is none."""
        row: sqlite3.Row | None = self._row("uid", eid)
        if row is None:
            raise KeyError(eid)
        return row["uid"]

    def last_sum(self, eid: str) -> str:
        """The sum of the line of the entry `eid` that counts last."""
        return self.source.con.execute(
            "SELECT sum FROM lines WHERE line = ?", (self[eid].lines[-1],)
        ).fetchone()["sum"]

    def id_of(self, uid: str) -> str:
        """The number that the entry with the fixed id `uid` has now; "" without one."""
        row: sqlite3.Row | None = self.source.con.execute(
            "SELECT id FROM entries WHERE uid = ?", (uid,)
        ).fetchone()
        return "" if row is None else row["id"]


class Layer(_Parts, core.entry.Folding):
    """Changes on top of a book that are not written; the book stays as it is. A part
    holds every changed entry, whatever its condition says."""

    def __init__(self, below: Book, whole: Layer | None = None) -> None:
        """`whole`: the layer that this one is a part of; they share the changes."""
        self.below: Book = below
        self.over: dict[str, core.entry.Entry] = {} if whole is None else whole.over
        # prefix -> the highest number among the changes
        self.top: dict[str, int] = {} if whole is None else whole.top

    def part(self, where: str) -> Layer:
        """This layer with only the entries of the SQL condition `where` below it."""
        return Layer(self.below.part(where), self)

    def _or_changed(self, column: str) -> str:
        """The ids of the changes, when there are any."""
        return f" OR {column} IN ({_texts(self.over)})" if self.over else ""

    def top_number(self, prefix: str) -> int:
        """The highest number with `prefix`, in the book or among the changes."""
        return max(self.below.top_number(prefix), self.top.get(prefix, 0))

    def id_of(self, uid: str) -> str:
        """As the book says; a change that adds an entry has no fixed id yet."""
        return self.below.id_of(uid)

    def __getitem__(self, eid: str) -> core.entry.Entry:
        """The entry `eid` as changed, else as it is in the book."""
        return self.over[eid] if eid in self.over else self.below[eid]

    def __setitem__(self, eid: str, e: core.entry.Entry) -> None:
        """Puts `e` on top."""
        self.over[eid] = e
        prefix: str = eid.partition("-")[0]
        self.top[prefix] = max(self.top.get(prefix, 0), core.change.num(eid))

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

    def _entries(self) -> dict[str, core.entry.Entry]:
        """Every entry by its id, as changed."""
        return {**dict(self.below.items()), **self.over}

    def values(self) -> ValuesView[core.entry.Entry]:
        """The entries, read in one go and not one by one."""
        return self._entries().values()

    def items(self) -> ItemsView[str, core.entry.Entry]:
        """The entries with their ids, read in one go."""
        return self._entries().items()


def layer(state: core.entry.State) -> core.entry.Folding:
    """`state` to put changes on, which `state` itself does not get."""
    return Layer(state) if isinstance(state, Book) else dict(state)


def some(state: core.entry.State, where: str) -> core.entry.State:
    """`state` with only the entries of the SQL condition `where`; all of them when it
    was folded from the lines, so who asks looks at each entry again."""
    return state.part(where) if isinstance(state, (Book, Layer)) else state


def text(x: str) -> str:
    """`x` as a text in an SQL condition. Written as bytes, so that no quote in it ends
    it; a half character becomes a ?, as in every entry
    (`persistence.jsonl.line.readable`)."""
    return f"CAST(x'{x.encode('utf-8', 'replace').hex()}' AS TEXT)"


def _texts(several: Iterable[str]) -> str:
    """Several texts, for IN (...)."""
    return ", ".join(map(text, several))
