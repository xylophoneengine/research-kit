"""The lines of an entry out of the index, under the numbers of today."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl, sqlite

OPEN_MAX: int = 50  # files that a Reader holds open


class Changed(ledger.errors.LedgerError):
    """A file is another one than when its size was looked at."""

    def __init__(self, name: str) -> None:
        """`name`: the file, below pm/ledger/."""
        super().__init__(
            f"{ledger.constants.DIR_REL}/{name} changes while rk reads it (a sync "
            "service at "
            "work?): run the command again"
        )


class Reader:
    """Reads single lines of the files, by where the index says that they stand."""

    def __init__(self, con: sqlite3.Connection, repo: Path) -> None:
        """Opens a file when a line of it is asked for."""
        self.con: sqlite3.Connection = con
        self.folder: Path = repo / ledger.constants.DIR_REL
        self.open: dict[str, BinaryIO] = {}

    def __enter__(self) -> Reader:
        """Itself; leaving it closes the files."""
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Closes the files."""
        self._close()

    def _close(self) -> None:
        """Closes every open file."""
        for fh in self.open.values():
            fh.close()
        self.open.clear()

    def lines(self, where: str = "1", *values: str) -> Iterator[tuple[int, bytes]]:
        """(number, bytes) of the lines that the SQL condition `where` over the table
        `lines` finds, in the order of their numbers."""
        for r in self.con.execute(
            "SELECT lines.line, lines.hash, parts.name, places.off, places.len, "
            "min(places.no) FROM lines JOIN places ON places.hash = lines.hash "
            f"JOIN parts ON parts.part = places.part WHERE {where} "
            "GROUP BY lines.line ORDER BY lines.line", values
        ):
            yield r["line"], self._bytes(r)

    def of(self, uids: Iterable[str]) -> list[core.change.Line]:
        """The lines about the entries `uids`, in the order of their numbers."""
        found: list[core.change.Line] = [
            (n, sqlite.check.event(line))
            for uid in uids
            for n, line in self.lines("uid = ?", uid)
        ]
        return sorted(found, key=lambda x: x[0])

    def _bytes(self, r: sqlite3.Row) -> bytes:
        """The line of a row of `lines`; `Changed` when another one stands there."""
        name: str = r["name"]
        if name not in self.open:
            if len(self.open) >= OPEN_MAX:
                self._close()
            try:
                self.open[name] = (self.folder / name).open("rb")
            except FileNotFoundError:
                raise Changed(name) from None
            except OSError as err:
                raise jsonl.weekly.Unreadable(err) from None
        fh: BinaryIO = self.open[name]
        fh.seek(r["off"])
        line: bytes = fh.read(r["len"])
        if sqlite.check.line_hash(line) != r["hash"]:
            raise Changed(name)
        return line


# ---- numbers ------------------------------------------------------------------------
class Moved(NamedTuple):
    """An entry that got another number."""

    now: str
    was: str  # the ones it had, "T-12, T-14"

Moves = dict[str, Moved]  # by the fixed id


def moved(con: sqlite3.Connection) -> Moves:
    """The entries that got another number, by the rule of core/numbers.py: of two lines
    that move one entry from the same number (both computers repaired) the earlier one
    counts; from the lowest number an entry had, step by step."""
    step: dict[tuple[str, str], str] = {}
    had: dict[str, set[str]] = {}
    for r in con.execute("SELECT uid, old, new FROM moves ORDER BY at, key"):
        step.setdefault((r["uid"], r["old"]), r["new"])
        had.setdefault(r["uid"], set()).update((r["old"], r["new"]))
    out: Moves = {}
    for uid, numbers in had.items():
        now: str = min(numbers, key=core.change.num)
        while (uid, now) in step:
            now = step[uid, now]
        out[uid] = Moved(now, ", ".join(sorted(numbers - {now}, key=core.change.num)))
    return out


def entry_numbers(
    events: list[core.change.Line], now: Moves
) -> dict[str, tuple[int, str]]:
    """Entry -> (the line of its first add, its number now), for those with an add."""
    out: dict[str, tuple[int, str]] = {}
    for n, ev in events:
        uid: str = sqlite.check.own_uid(ev)
        if ev["ev"] == "add" and uid not in out:
            out[uid] = n, now[uid].now if uid in now else str(ev["id"])
    return out


def known_numbers(
    con: sqlite3.Connection, events: list[core.change.Line], now: Moves,
    numbers: dict[str, tuple[int, str]], stale: set[str],
) -> dict[str, str]:
    """Entry -> its number now, for all that `events` name: by its id alone, so that a
    lost renumber line leaves no link behind that means another entry. `numbers` as from
    `_numbers`; the rows of the entries `stale` are not asked."""
    out: dict[str, str] = {uid: eid for uid, (_, eid) in numbers.items()}
    out.update((uid, x.now) for uid, x in now.items())
    named: set[str] = {u for _, ev in events for u in core.change.line_ids(ev).values()}
    for uid in named - out.keys() - stale:
        for r in con.execute("SELECT id FROM entries WHERE uid = ?", (uid,)):
            out[uid] = r["id"]
    return out


def _renumbered(
    ev: core.change.Event, now: Moves, known: dict[str, str]
) -> core.change.Event:
    """`ev` under the numbers `known` of the entries that it names; a renumber line as
    the change that core/numbers.py makes of it."""
    ids: dict[str, str] = core.change.line_ids(ev)
    uid: str = ids[str(ev["id"])]
    if ev["ev"] == "renumber":
        was: str = f"{now[uid].was} until {ev['ts']}"
        return {**ev, "id": known[uid], "f": {"was": was}}
    new: dict[str, str] = {x: y for x, u in ids.items() if (y := known.get(u, x)) != x}
    return core.numbers.reread(ev, new) if new else ev


# ---- lines -> entries ---------------------------------------------------------------
class Folded(NamedTuple):
    """Entries and the lines that made them."""

    state: core.entry.Folding
    rows: list[core.change.Line]  # the lines that count, under the numbers of now
    names: set[tuple[str, str]]  # (entry, another one that its lines name)
    orphans: dict[str, str]  # entry without an add -> its number in a line
    # (entry, another line that adds one with its fixed id, the two titles)
    twice: list[tuple[str, int, str, str]]


def _title(add: core.change.Event) -> str:
    """The title in an add line, on one line."""
    return " ".join(str(core.change.fields(add["f"]).get("title")).split())


def _counting(
    events: list[core.change.Line], numbers: dict[str, tuple[int, str]], out: Folded
) -> Iterator[tuple[str, int, core.change.Line]]:
    """(its entry, the number of the entry's add, the line) for each of `events` that
    counts. A second add of an entry does not, nor does an old line that stands there
    already: two computers that both moved the ledger may have tied it to other
    entries. Any other second add may be of another entry: `out.twice` keeps it, and
    `check.unread` tells of it (D-819)."""
    adds: dict[str, core.change.Event] = {}  # entry -> its first add
    old: set[tuple[str, str]] = set()  # (entry, its line without the ids)
    for n, ev in events:
        uid: str = sqlite.check.own_uid(ev)
        if uid not in numbers:
            out.orphans.setdefault(uid, str(ev["id"]))
            continue
        add: int = numbers[uid][0]
        if n == add:
            adds[uid] = ev
        elif ev["ev"] == "add":
            if core.change.old_id(ev) != core.change.old_id(adds[uid]):
                out.twice.append((uid, n, _title(adds[uid]), _title(ev)))
            continue
        if "sum" not in ev:
            line: tuple[str, str] = (uid, core.change.old_id(ev))
            if line in old:
                continue
            old.add(line)
        yield uid, add, (n, ev)


def folded(
    events: list[core.change.Line], now: Moves, numbers: dict[str, tuple[int, str]],
    known: dict[str, str],
) -> Folded:
    """The entries that `events` make, all lines of each of them; `numbers` and `known`
    as from the functions of these names. A claim on what is no stage has no effect."""
    out: Folded = Folded({}, [], set(), {}, [])
    kept: list[tuple[int, bool, core.change.Line]] = []
    for uid, add, (n, ev) in _counting(events, numbers, out):
        out.names.update(
            (uid, x) for x in core.change.line_ids(ev).values() if x != uid
        )
        # a line older than the add (a clock that is behind) counts right after it
        kept.append((max(n, add), n != add, (n, _renumbered(ev, now, known))))
    for _, _, (n, ev) in sorted(kept, key=lambda x: x[:2]):
        e: core.entry.Entry | None = out.state.get(str(ev["id"]))
        if ev["ev"] == "claim":
            if e is not None and e.type != "stage":
                continue
        elif e is not None:
            ev = {**ev, "f": core.entry.whole(ev, e), "less": {}, "more": {}}
        entry_types.fold.fold_as_given([(n, ev)], out.state)
        out.rows.append((n, ev))
    return out


# ---- what others ask of the lines ---------------------------------------------------
def lines_of(
    con: sqlite3.Connection, repo: Path, ids: Iterable[str]
) -> dict[str, list[core.change.Line]]:
    """The lines about each of the entries `ids`, in the order in which they count,
    under the numbers of now."""
    uids: list[str] = [
        r["uid"] for eid in ids
        for r in con.execute("SELECT uid FROM entries WHERE id = ?", (eid,))
    ]
    with Reader(con, repo) as reader:
        events: list[core.change.Line] = reader.of(uids)
    out: dict[str, list[core.change.Line]] = {eid: [] for eid in ids}
    for n, ev in _as_now(con, events):
        out[str(ev["id"])].append((n, ev))
    return out


def all_lines(
    con: sqlite3.Connection, repo: Path,
    read: Callable[[bytes], core.change.Event] = sqlite.check.event,
) -> list[core.change.Line]:
    """Every line that counts, as `lines_of` gives them. `read`: json.loads for the
    texts as they were written, half characters and all."""
    return _as_now(con, [(n, read(line)) for n, line in counted(con, repo)])


def _as_now(
    con: sqlite3.Connection, events: list[core.change.Line]
) -> list[core.change.Line]:
    """`events`, all lines of each entry that they are about, in the order in which they
    count and under the numbers of now."""
    now: Moves = moved(con)
    numbers: dict[str, tuple[int, str]] = entry_numbers(events, now)
    known: dict[str, str] = known_numbers(con, events, now, numbers, set())
    return folded(events, now, numbers, known).rows


def counted(con: sqlite3.Connection, repo: Path) -> list[tuple[int, bytes]]:
    """(number, bytes) of every line that counts for an entry, by their numbers."""
    with Reader(con, repo) as reader:
        return list(reader.lines("lines.line IN (SELECT line FROM events)"))


def holds(con: sqlite3.Connection, line: bytes) -> bool:
    """Whether the very line `line` stands in one of the files."""
    return con.execute(
        "SELECT 1 FROM places WHERE hash = ?", (sqlite.check.line_hash(line),)
    ).fetchone() is not None


def numbers_of(con: sqlite3.Connection, lines: Iterable[bytes]) -> set[int]:
    """The numbers of those of `lines` that stand in one of the files and count."""
    return {
        r["line"]
        for x in lines
        for r in con.execute(
            "SELECT line FROM lines WHERE hash = ?", (sqlite.check.line_hash(x),)
        )
    }


def places_of(con: sqlite3.Connection, numbers: Iterable[int]) -> dict[int, str]:
    """Number of a line -> where a person finds it, "2026/12-W52-ledger.jsonl:17": in
    the file of its week, else in a copy. Without those that have another number by
    now."""
    out: dict[int, str] = {}
    for n in numbers:
        found: list[str] = [f"{r['name']}:{r['no']}" for r in con.execute(
            "SELECT parts.name, places.no FROM lines "
            "JOIN places ON places.hash = lines.hash "
            "JOIN parts ON parts.part = places.part WHERE lines.line = ? "
            "ORDER BY parts.name, places.no", (n,)
        )]
        weeks: list[str] = [
            x for x in found if jsonl.weekly.WEEK_RE.fullmatch(x.rpartition(":")[0])
        ]
        if found:
            out[n] = (weeks or found)[0]
    return out
