"""How the index is filled from a ledger kept as one file per week.

It fills the tables of index.py, with a few that only this form needs (WEEKLY there):
`places` holds where every line stands, `lines` each line once, and its entries are
folded from those by core/model.py, as ever. The rows follow from the files alone, never
from the order in which they came: who takes in one new line and who builds everything
anew get the same ones.

What has changed since is found file by file, and only the entries that a changed line
is about are folded again. The number of a line is its second, then its rank there: by
its time, then by where it stands. A line that cannot be read is named (`trouble`) and
stops nothing else.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, search

# ponytail: a million lines in one second at most; more would run into the next second
RANK_BITS: int = 20
LAST_S: int = 1 << 33  # a line number has 53 bits then, what a number in a page holds
NAMED_MAX: int = 5  # so many lines of trouble are named, of each kind
OPEN_MAX: int = 50  # files that a Reader holds open
NUMBER_RE: re.Pattern[bytes] = re.compile(rb'"([A-Z]{1,3}-[1-9]\d{0,8})"')
NO_LINE: str = "not a line of the ledger; only this line is left out"
UNFINISHED: str = (
    "the last line is not finished (a sync service still at work, or the power went); "
    "only this line is left out"
)
BY_HAND: str = "somebody changed this line; it counts as it is now"
FOREIGN: str = "it says that it is another project's ledger"


class Changed(core.model.LedgerError):
    """A file is another one than when its size was looked at."""

    def __init__(self, name: str) -> None:
        """`name`: the file, below pm/ledger/."""
        super().__init__(
            f"{core.parts.DIR_REL}/{name} changes while rk reads it (a sync service at "
            "work?): run the command again"
        )


class Move(NamedTuple):
    """An entry that needs another number, since an earlier one has it."""

    uid: str
    old: str
    new: str
    title: str


class Doubles(core.model.DuplicateId):
    """Entries that have one number."""

    def __init__(self, twice: dict[str, list[str]], moves: list[Move]) -> None:
        """`twice`: number -> its entries, the one that was added first in front;
        `moves`: what gives each of the others a number of its own."""
        super().__init__(
            f"{core.parts.DIR_REL}: duplicate id {', '.join(twice)}; "
            f"{core.model.fix_hint()}"
        )
        self.twice: dict[str, list[str]] = twice
        self.moves: list[Move] = moves


# ---- reading a file -----------------------------------------------------------------


class _Line(NamedTuple):
    """A line that counts, where it stands in a file."""

    no: int  # from 1
    off: int
    size: int
    hash: int
    at: float  # its time in seconds
    ev: core.model.Event


def _hash(line: bytes) -> int:
    """The name of a line, made of its bytes without the line end; 8 bytes, as SQLite
    holds them."""
    digest: bytes = hashlib.blake2b(line, digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _guard(data: bytes) -> bytes:
    """What tells whether the indexed bytes are still the same: all of them, since a
    line may be changed in the middle while another one is written at the end."""
    return hashlib.blake2b(data, digest_size=16).digest()


def _event(line: bytes) -> core.model.Event:
    """What a line says, with a ? for each half character, which an older rk took."""
    return core.model.readable(line, [(1, json.loads(line))])[0][1]


def _own(ev: core.model.Event) -> str:
    """The fixed id of the entry that a line is about."""
    return core.parts.line_ids(ev)[str(ev["id"])]


def _to(move: core.model.Event) -> str:
    """The number that a renumber line gives; "" when it says none."""
    f: object = move["f"]
    return str(f.get("to", "")) if isinstance(f, dict) else ""


def _try(ev: core.model.Event) -> None:
    """Puts the line `ev` alone into an entry, an open stage, which takes every kind of
    line; an error when it cannot count."""
    eid: str = str(ev["id"])
    stage: core.model.Entry = core.model.Entry(
        eid, "stage", "", "open", "", "", "", [], [], "", "", {}, []
    )
    f: dict[str, object] = core.parts.whole(ev, stage)
    if ev["ev"] == "renumber":
        to: str = _to(ev)
        if not ledger.constants.ID_RE.match(to) or (
            core.model.num(to) <= core.model.num(eid)
        ):
            raise ValueError("no higher number")
        f = {"to": to}  # an older one has `lines` too, which nothing here reads
    core.model.fold_as_given(
        [(0, {**ev, "f": f})], {} if ev["ev"] == "add" else {eid: stage}
    )


def _fault(ev: object) -> str:
    """Why `ev` does not count as a line of the ledger; "" when it does."""
    if not isinstance(ev, dict) or not isinstance(ev.get("f"), dict):
        return NO_LINE
    if kind := core.parts.unknown_kind(ev):
        return (
            f"a line of the kind {kind!r}, which this rk does not know: update "
            "research-kit; only this line is left out"
        )
    at: float | None = core.model.time_of(ev)
    if at is None or not 0 <= at < LAST_S:
        return NO_LINE
    if str(ev.get("id")) not in core.parts.line_ids(ev):
        return NO_LINE
    try:
        _try(ev)
    except (core.model.LedgerError, KeyError, ValueError, TypeError, RecursionError):
        return NO_LINE
    return ""


class _Found:
    """The lines of a file, or of its new end."""

    def __init__(self, project: str, before: int = 0) -> None:
        """`before`: how many lines of the file are known already."""
        self.project: str = project
        self.no: int = before
        self.lines: list[_Line] = []
        self.bad: list[tuple[int, str, str]] = []  # (line, what is wrong, numbers)

    def read(self, data: bytes, off: int) -> int:
        """Takes in the whole lines of `data`, which begins at `off` in the file; where
        they end. The last one counts without a line end when it can be read."""
        end: int = data.rfind(b"\n") + 1
        rows: list[bytes] = data[:end].split(b"\n")[:-1]
        last: bytes = data[end:]
        if last.strip() and self._is_whole(last):
            rows.append(last)
            end, last = len(data), b""
        for raw in rows:
            self.no += 1
            line: bytes = raw.strip()
            if self.no == 1:
                line = line.removeprefix(core.parts.BOM)
            if line:
                self._take(line, off + raw.find(line))
            off += len(raw) + 1
        if last.strip():  # it is read again when it is finished
            self._leave_out(self.no + 1, last, UNFINISHED)
        return end

    @staticmethod
    def _is_whole(line: bytes) -> bool:
        """The line can be read."""
        try:
            json.loads(line)
        except (ValueError, RecursionError):
            return False
        return True

    def _leave_out(self, no: int, line: bytes, why: str) -> None:
        """Names a line that does not count. The numbers in it are used all the same."""
        ids: set[str] = {x.decode("ascii") for x in NUMBER_RE.findall(line)}
        self.bad.append((no, why, ",".join(sorted(ids))))

    def _take(self, line: bytes, off: int) -> None:
        """One line, which begins at `off`."""
        try:
            ev: core.model.Event = _event(line)
        except (ValueError, RecursionError):
            return self._leave_out(self.no, line, NO_LINE)
        if named := core.parts.projects(line):  # it says whose ledger this is
            if named != [self.project]:
                self._leave_out(self.no, line, FOREIGN)
            return None
        if why := _fault(ev):
            return self._leave_out(self.no, line, why)
        if core.parts.sum_fits(line) is False:
            self.bad.append((self.no, BY_HAND, ""))
        at: float = core.model.time_of(ev) or 0.0
        self.lines.append(_Line(self.no, off, len(line), _hash(line), at, ev))
        return None


class Reader:
    """Reads single lines of the files, by where the index says that they stand."""

    def __init__(self, con: sqlite3.Connection, repo: Path) -> None:
        """Opens a file when a line of it is asked for."""
        self.con: sqlite3.Connection = con
        self.folder: Path = repo / core.parts.DIR_REL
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

    def of(self, uids: Iterable[str]) -> list[core.model.Line]:
        """The lines about the entries `uids`, in the order of their numbers."""
        found: list[core.model.Line] = [
            (n, _event(line)) for uid in uids for n, line in self.lines("uid = ?", uid)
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
        fh: BinaryIO = self.open[name]
        fh.seek(r["off"])
        line: bytes = fh.read(r["len"])
        if _hash(line) != r["hash"]:
            raise Changed(name)
        return line


# ---- numbers ------------------------------------------------------------------------


class Moved(NamedTuple):
    """An entry that got another number."""

    now: str
    was: str  # the ones it had, "T-12, T-14"


Moves = dict[str, Moved]  # by the fixed id


def moved(con: sqlite3.Connection) -> Moves:
    """The entries that got another number, by the rule of core/clashes.py: of two lines
    that move one entry from the same number (both computers repaired) the earlier one
    counts; from the lowest number an entry had, step by step."""
    step: dict[tuple[str, str], str] = {}
    had: dict[str, set[str]] = {}
    for r in con.execute("SELECT uid, old, new FROM moves ORDER BY at, key"):
        step.setdefault((r["uid"], r["old"]), r["new"])
        had.setdefault(r["uid"], set()).update((r["old"], r["new"]))
    out: Moves = {}
    for uid, numbers in had.items():
        now: str = min(numbers, key=core.model.num)
        while (uid, now) in step:
            now = step[uid, now]
        out[uid] = Moved(now, ", ".join(sorted(numbers - {now}, key=core.model.num)))
    return out


def _numbers(events: list[core.model.Line], now: Moves) -> dict[str, tuple[int, str]]:
    """Entry -> (the line of its first add, its number now), for those with an add."""
    out: dict[str, tuple[int, str]] = {}
    for n, ev in events:
        uid: str = _own(ev)
        if ev["ev"] == "add" and uid not in out:
            out[uid] = n, now[uid].now if uid in now else str(ev["id"])
    return out


def under(ev: core.model.Event, new: dict[str, str]) -> core.model.Event:
    """`ev` with other numbers (old -> new) wherever it names entries, also in what it
    adds and takes away."""
    if all(x == y for x, y in new.items()):
        return ev
    out: core.model.Event = core.clashes.reread(ev, new)
    for change in ("more", "less"):
        if isinstance(ev.get(change), dict):
            out[change] = core.clashes.reread({**ev, "f": ev[change]}, new)["f"]
    return out


def _known(
    con: sqlite3.Connection, events: list[core.model.Line], now: Moves,
    numbers: dict[str, tuple[int, str]], stale: set[str],
) -> dict[str, str]:
    """Entry -> its number now, for all that `events` name: by its id alone, so that a
    lost renumber line leaves no link behind that means another entry. `numbers` as from
    `_numbers`; the rows of the entries `stale` are not asked."""
    out: dict[str, str] = {uid: eid for uid, (_, eid) in numbers.items()}
    out.update((uid, x.now) for uid, x in now.items())
    named: set[str] = {u for _, ev in events for u in core.parts.line_ids(ev).values()}
    for uid in named - out.keys() - stale:
        for r in con.execute("SELECT id FROM entries WHERE uid = ?", (uid,)):
            out[uid] = r["id"]
    return out


def _renumbered(
    ev: core.model.Event, now: Moves, known: dict[str, str]
) -> core.model.Event:
    """`ev` under the numbers `known` of the entries that it names; a renumber line as
    the change that core/clashes.py makes of it."""
    ids: dict[str, str] = core.parts.line_ids(ev)
    uid: str = ids[str(ev["id"])]
    if ev["ev"] == "renumber":
        was: str = f"{now[uid].was} until {ev['ts']}"
        return {**ev, "id": known[uid], "f": {"was": was}}
    return under(ev, {x: known.get(u, x) for x, u in ids.items()})


# ---- lines -> entries ---------------------------------------------------------------


class _Folded(NamedTuple):
    """Entries and the lines that made them."""

    state: core.model.Folding
    rows: list[core.model.Line]  # the lines that count, under the numbers of now
    names: set[tuple[str, str]]  # (entry, another one that its lines name)
    orphans: dict[str, str]  # entry without an add -> its number in a line


def _folded(
    events: list[core.model.Line], now: Moves, numbers: dict[str, tuple[int, str]],
    known: dict[str, str],
) -> _Folded:
    """The entries that `events` make, all lines of each of them; `numbers` and `known`
    as from the functions of these names. A second add of an entry has no effect, nor
    has a claim on what is no stage."""
    out: _Folded = _Folded({}, [], set(), {})
    kept: list[tuple[int, bool, core.model.Line]] = []
    for n, ev in events:
        uid: str = _own(ev)
        if uid not in numbers:
            out.orphans.setdefault(uid, str(ev["id"]))
            continue
        add: int = numbers[uid][0]
        if ev["ev"] == "add" and n != add:
            continue
        out.names.update((uid, x) for x in core.parts.line_ids(ev).values() if x != uid)
        # a line older than the add (a clock that is behind) counts right after it
        kept.append((max(n, add), n != add, (n, _renumbered(ev, now, known))))
    for _, _, (n, ev) in sorted(kept, key=lambda x: x[:2]):
        e: core.model.Entry | None = out.state.get(str(ev["id"]))
        if e is not None:
            if ev["ev"] == "claim" and e.type != "stage":
                continue
            ev = {**ev, "f": core.parts.whole(ev, e)}
        core.model.fold_as_given([(n, ev)], out.state)
        out.rows.append((n, ev))
    return out


# ---- what changed -------------------------------------------------------------------


class _Change:
    """What is new in the files since they were indexed, put into the index."""

    def __init__(
        self, con: sqlite3.Connection, repo: Path, project: str, fts: bool
    ) -> None:
        """`fts`: the full-text table can be filled."""
        self.con: sqlite3.Connection = con
        self.repo: Path = repo
        self.project: str = project
        self.fts: bool = fts
        self.before: Moves = moved(con)
        self.touched: set[str] = set()  # the entries to be folded again
        # second -> lines (hash -> time, entry) that may have another number there now
        self.found: dict[int, dict[int, tuple[float, str]]] = {}
        self.lost: dict[int, str] = {}  # a line that left a file -> that file

    def run(self) -> str:
        """Takes in every file that is not as it was; how, as `index.sync` says it."""
        disk: dict[str, tuple[int, int]] = core.store.week_files(self.repo)
        have: dict[str, sqlite3.Row] = {
            r["name"]: r for r in self.con.execute("SELECT * FROM parts")
        }
        how: str = "tail"
        for name in sorted({*have, *disk}):
            old: sqlite3.Row | None = have.get(name)
            now: tuple[int, int] | None = disk.get(name)
            if old is not None and (old["size"], old["mtime"]) == now:
                continue
            if old is None or now is None or not self._grown(old, now):
                self._anew(name, old, now)
                how = "part"
        self._lose()
        for sec in sorted(self.found):
            self._number(sec)
        self._refold()
        return how

    # ---- files -> places

    def _bytes(self, name: str, now: tuple[int, int]) -> bytes:
        """The file `name`, which had the size and time `now`."""
        try:
            data: bytes = (self.repo / core.parts.DIR_REL / name).read_bytes()
        except FileNotFoundError:
            raise Changed(name) from None
        if len(data) != now[0]:
            raise Changed(name)
        return data

    def _grown(self, old: sqlite3.Row, now: tuple[int, int]) -> bool:
        """The file only got more lines at its end: takes those in."""
        at: int = old["indexed"]
        if now[0] <= at or not at or old["why"]:
            return False
        data: bytes = self._bytes(old["name"], now)
        if data[at - 1:at] != b"\n" or _guard(data[:at]) != old["guard"]:
            return False
        self.con.execute(  # the last line, which was not finished
            "DELETE FROM bad WHERE part = ? AND no > ?", (old["part"], old["lines"])
        )
        found: _Found = _Found(self.project, old["lines"])
        end: int = at + found.read(data[at:], at)
        self._keep(old["part"], found, {})
        self.con.execute(
            "UPDATE parts SET size = ?, mtime = ?, indexed = ?, guard = ?, lines = ? "
            "WHERE part = ?", (*now, end, _guard(data[:end]), found.no, old["part"])
        )
        return True

    def _anew(
        self, name: str, old: sqlite3.Row | None, now: tuple[int, int] | None
    ) -> None:
        """The file is new, was changed inside, or is gone (`now` None)."""
        part: int = old["part"] if old is not None else self.con.execute(
            "SELECT coalesce(max(part), 0) + 1 FROM parts"
        ).fetchone()[0]
        was: dict[int, int] = {}  # line -> its first place in the file
        for r in self.con.execute(
            "SELECT hash, no FROM places WHERE part = ? ORDER BY no", (part,)
        ):
            was.setdefault(r["hash"], r["no"])
        for t in ("places", "bad", "parts"):
            self.con.execute(f"DELETE FROM {t} WHERE part = ?", (part,))
        found: _Found = _Found(self.project)
        if now is not None:
            self._read(part, name, now, found)
        self._keep(part, found, was)
        here: set[int] = {x.hash for x in found.lines}
        self.lost.update((h, name) for h in was if h not in here)

    def _read(
        self, part: int, name: str, now: tuple[int, int], found: _Found
    ) -> None:
        """Reads the whole file into `found`, when it is this project's."""
        data: bytes = self._bytes(name, now)
        fault: core.parts.Fault | None = core.parts.fault(data, self.project, name)
        counts: bool = fault is None or fault.counts
        # without a line in it nobody can say yet whose file it is
        end: int = found.read(data, 0) if counts and data.strip() else 0
        self.con.execute("INSERT INTO parts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            part, name, *now, end, _guard(data[:end]), found.no,
            fault.why if fault else "", int(counts),
        ))

    def _keep(self, part: int, found: _Found, was: dict[int, int]) -> None:
        """Puts the lines of a file into `places`. `was`: where they stood before."""
        self.con.executemany("INSERT INTO places VALUES (?, ?, ?, ?, ?)", [
            (part, x.no, x.off, x.size, x.hash) for x in found.lines
        ])
        self.con.executemany("INSERT INTO bad VALUES (?, ?, ?, ?)", [
            (part, *x) for x in found.bad
        ])
        first: dict[int, int] = {}
        for x in found.lines:
            if first.setdefault(x.hash, x.no) == x.no and was.get(x.hash) != x.no:
                self.found.setdefault(int(x.at), {})[x.hash] = x.at, _own(x.ev)
        moves: list[tuple[object, ...]] = [
            (x.hash, _own(x.ev), x.ev["id"], _to(x.ev), x.ev["ts"], x.at,
             core.parts.old_id(x.ev))
            for x in found.lines if x.ev["ev"] == "renumber"
        ]
        self.con.executemany(
            "INSERT OR IGNORE INTO moves VALUES (?, ?, ?, ?, ?, ?, ?)", moves
        )

    # ---- places -> lines

    def _lose(self) -> None:
        """Lines that left a file: those that now stand in none are gone."""
        con: sqlite3.Connection = self.con
        for h, name in self.lost.items():
            r: sqlite3.Row | None = con.execute(
                "SELECT lines.uid, lines.at, entries.id FROM lines LEFT JOIN entries "
                "ON entries.uid = lines.uid WHERE lines.hash = ?", (h,)
            ).fetchone()
            if r is None:
                continue
            self.found.setdefault(int(r["at"]), {})  # another place may be the first
            if con.execute("SELECT 1 FROM places WHERE hash = ?", (h,)).fetchone():
                continue
            self.touched.add(r["uid"])
            con.execute("DELETE FROM lines WHERE hash = ?", (h,))
            con.execute("DELETE FROM moves WHERE hash = ?", (h,))
            con.execute(
                "INSERT OR IGNORE INTO gone VALUES (?, ?, ?)", (h, name, r["id"] or "")
            )

    def _place(self, line: int) -> tuple[int, str]:
        """(number in the file, file) of the first place where a line stands."""
        no, name = self.con.execute(
            "SELECT places.no, parts.name FROM places JOIN parts "
            "ON parts.part = places.part WHERE places.hash = ? "
            "ORDER BY places.no, parts.name LIMIT 1", (line,)
        ).fetchone()
        return no, name

    def _number(self, sec: int) -> None:
        """Numbers the lines of one second; what has another number now is folded
        again."""
        low: int = sec << RANK_BITS
        was: dict[int, int] = {}
        lines: dict[int, tuple[float, str]] = {}
        for r in self.con.execute(
            "SELECT * FROM lines WHERE line BETWEEN ? AND ?",
            (low, low + (1 << RANK_BITS) - 1),
        ):
            was[r["hash"]] = r["line"]
            lines[r["hash"]] = r["at"], r["uid"]
        lines.update(self.found[sec])
        order: list[int] = list(lines)
        if len(order) > 1:
            order.sort(key=lambda h: (lines[h][0], self._place(h)))
        new: list[tuple[int, int, str, float]] = [
            (n, h, lines[h][1], lines[h][0])
            for n, h in enumerate(order, low) if was.get(h) != n
        ]
        self.con.executemany("DELETE FROM lines WHERE hash = ?", [(x[1],) for x in new])
        self.con.executemany("INSERT INTO lines VALUES (?, ?, ?, ?)", new)
        self.touched.update(x[2] for x in new)

    # ---- lines -> entries

    def _refold(self) -> None:
        """Makes the rows of the `touched` entries anew from their lines."""
        con: sqlite3.Connection = self.con
        con.execute("DELETE FROM gone WHERE hash IN (SELECT hash FROM places)")
        now: Moves = moved(con)
        other: set[str] = {
            uid for uid in {*now, *self.before} if now.get(uid) != self.before.get(uid)
        }
        self.touched |= other
        if not self.touched:
            return
        events: list[core.model.Line] = self._events()
        numbers: dict[str, tuple[int, str]] = _numbers(events, now)
        if naming := self._naming(other, numbers):
            self.touched |= naming
            events = self._events()
            numbers = _numbers(events, now)
        self._refuse_doubles(events, numbers)
        made: _Folded = _folded(
            events, now, numbers, _known(con, events, now, numbers, self.touched)
        )
        cited: set[str] = self._clear() | set(made.state)
        cited |= search.index.write_rows(con, made.state, {
            eid: search.index.Key(add, uid) for uid, (add, eid) in numbers.items()
        }, made.rows, self.fts)
        con.executemany("INSERT INTO names VALUES (?, ?)", sorted(made.names))
        con.executemany("INSERT INTO orphans VALUES (?, ?)", made.orphans.items())
        search.index.recount(con, sorted(cited))
        search.index.rechain(con)

    def _naming(
        self, other: set[str], numbers: dict[str, tuple[int, str]]
    ) -> set[str]:
        """The entries that are not `touched` and name one with another number now: one
        of `other`, or a touched one whose row has not its number in `numbers`."""
        for uid in self.touched - other:
            row: sqlite3.Row | None = self.con.execute(
                "SELECT id FROM entries WHERE uid = ?", (uid,)
            ).fetchone()
            now: str | None = numbers[uid][1] if uid in numbers else None
            if now != (None if row is None else row["id"]):
                other = {*other, uid}
        return {
            r["src"] for uid in other
            for r in self.con.execute("SELECT src FROM names WHERE dst = ?", (uid,))
        } - self.touched

    def _events(self) -> list[core.model.Line]:
        """All lines of the `touched` entries, in the order of their numbers. With one
        stage come all of them, since a claim ends the one on another stage."""
        with Reader(self.con, self.repo) as reader:
            events: list[core.model.Line] = reader.of(self.touched)
            stages: set[str] = {r["uid"] for r in self.con.execute(
                "SELECT uid FROM entries WHERE type = 'stage'"
            )}
            if not stages & self.touched and not any(
                str(ev["id"]).startswith("S-") for _, ev in events
            ):
                return events
            events += reader.of(stages - self.touched)
        self.touched |= stages
        return sorted(events, key=lambda x: x[0])

    def _refuse_doubles(
        self, events: list[core.model.Line], numbers: dict[str, tuple[int, str]]
    ) -> None:
        """`Doubles` when two of the entries `numbers`, or one of them and one that was
        not touched, have one number."""
        times: dict[int, float] = {
            n: core.model.time_of(ev) or 0.0 for n, ev in events if ev["ev"] == "add"
        }
        having: dict[str, list[tuple[float, str]]] = {}
        for uid, (add, eid) in numbers.items():
            having.setdefault(eid, []).append((times[add], uid))
        for eid, found in having.items():
            found += [
                (r["at"], r["uid"]) for r in self.con.execute(
                    "SELECT entries.uid, lines.at FROM entries JOIN lines "
                    "ON lines.line = entries.first_line WHERE entries.id = ?", (eid,)
                ) if r["uid"] not in self.touched
            ]
        twice: dict[str, list[str]] = {
            eid: [uid for _, uid in sorted(having[eid])]
            for eid in sorted(having) if len(having[eid]) > 1
        }
        if twice:
            raise Doubles(twice, self._moves(twice, events, numbers))

    def _moves(
        self, twice: dict[str, list[str]], events: list[core.model.Line],
        numbers: dict[str, tuple[int, str]],
    ) -> list[Move]:
        """A free number for every entry of `twice` but the first of each: one that no
        entry has or had."""
        con: sqlite3.Connection = self.con
        used: set[str] = {eid for _, eid in numbers.values()}
        used.update(str(ev["id"]) for _, ev in events)
        for r in con.execute("SELECT old, new FROM moves"):
            used.update((r["old"], r["new"]))
        used.update(r["id"] for r in con.execute("SELECT id FROM orphans"))
        # the highest of each prefix will do, and there may be many entries
        used.update(r["id"] for r in con.execute(
            "SELECT id, max(num) FROM entries GROUP BY prefix"
        ))
        titles: dict[str, str] = {}
        for _, ev in events:
            f: object = ev["f"]
            if ev["ev"] == "add" and isinstance(f, dict):
                titles[_own(ev)] = str(f.get("title"))
        out: list[Move] = []
        for old, uids in twice.items():
            for uid in uids[1:]:
                new: str = core.model.next_id(used, old.split("-")[0])
                used.add(new)
                for r in con.execute("SELECT title FROM entries WHERE uid = ?", (uid,)):
                    titles.setdefault(uid, r["title"])  # one that was there before
                out.append(Move(uid, old, new, titles[uid]))
        return out

    def _clear(self) -> set[str]:
        """Takes the rows of the `touched` entries out; the numbers they linked to."""
        con: sqlite3.Connection = self.con
        old: list[tuple[int, str]] = [
            (r["rid"], r["id"]) for uid in sorted(self.touched) for r in con.execute(
                "SELECT rid, id FROM entries WHERE uid = ?", (uid,)
            )
        ]
        if self.fts:  # False from here on: another Python made that table
            self.fts = search.index.clear_fts(con, [rid for rid, _ in old])
        ids: list[tuple[str]] = [(eid,) for _, eid in old]
        cited: set[str] = {
            r["dst"] for x in ids
            for r in con.execute("SELECT dst FROM links WHERE src = ?", x)
        }
        for table, column in (
            ("links", "src"), ("files", "id"), ("events", "id"), ("entries", "id")
        ):
            con.executemany(f"DELETE FROM {table} WHERE {column} = ?", ids)
        uids: list[tuple[str]] = [(uid,) for uid in self.touched]
        con.executemany("DELETE FROM names WHERE src = ?", uids)
        con.executemany("DELETE FROM orphans WHERE uid = ?", uids)
        return cited


# ---- what index.py asks for ---------------------------------------------------------


def unchanged(con: sqlite3.Connection, repo: Path) -> bool:
    """Every file has the size and the time that it had when it was indexed."""
    return core.store.week_files(repo) == {
        r["name"]: (r["size"], r["mtime"])
        for r in con.execute("SELECT name, size, mtime FROM parts")
    }


def update(
    con: sqlite3.Connection, repo: Path, project: str, meta: dict[str, str]
) -> str:
    """Brings the rows up to the weekly files of `project`, inside the caller's write
    transaction; what that took, as `index.sync` says it. `meta`: what the index says
    of itself."""
    first: bool = meta.get("project") != project
    if first and search.index.of_weeks(meta):  # another project was in this place
        con.execute("DELETE FROM gone")
    change: _Change = _Change(
        con, repo, project,
        search.index.clear(con) if first else meta.get("fts") == "1",
    )
    how: str = change.run()
    con.execute(
        "INSERT OR REPLACE INTO meta VALUES ('fts', ?)", (str(int(change.fts)),)
    )
    return "rebuild" if first else how


# ---- what others ask of the lines ---------------------------------------------------


def lines_of(
    con: sqlite3.Connection, repo: Path, ids: Iterable[str]
) -> dict[str, list[core.model.Line]]:
    """The lines about each of the entries `ids`, in the order in which they count,
    under the numbers of now."""
    uids: list[str] = [
        r["uid"] for eid in ids
        for r in con.execute("SELECT uid FROM entries WHERE id = ?", (eid,))
    ]
    now: Moves = moved(con)
    with Reader(con, repo) as reader:
        events: list[core.model.Line] = reader.of(uids)
    out: dict[str, list[core.model.Line]] = {eid: [] for eid in ids}
    numbers: dict[str, tuple[int, str]] = _numbers(events, now)
    known: dict[str, str] = _known(con, events, now, numbers, set())
    for n, ev in _folded(events, now, numbers, known).rows:
        out[str(ev["id"])].append((n, ev))
    return out


def counted(con: sqlite3.Connection, repo: Path) -> list[tuple[int, bytes]]:
    """(number, bytes) of every line that counts for an entry, by their numbers."""
    with Reader(con, repo) as reader:
        return list(reader.lines("lines.line IN (SELECT line FROM events)"))


def holds(con: sqlite3.Connection, line: bytes) -> bool:
    """Whether the very line `line` stands in one of the files."""
    return con.execute(
        "SELECT 1 FROM places WHERE hash = ?", (_hash(line),)
    ).fetchone() is not None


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
            x for x in found if core.parts.WEEK_RE.fullmatch(x.rpartition(":")[0])
        ]
        if found:
            out[n] = (weeks or found)[0]
    return out


def trouble(con: sqlite3.Connection) -> list[str]:
    """What a command says of damage: files that are not read, lines that cannot be read
    or were changed, lines that are gone."""
    here: str = core.parts.DIR_REL
    out: list[str] = [
        f"{here}/{r['name']}: {r['why']}; its lines "
        f"{'count all the same' if r['counts'] else 'are not read'}"
        for r in con.execute(
            "SELECT name, why, counts FROM parts WHERE why != '' ORDER BY name LIMIT ?",
            (NAMED_MAX,),
        )
    ]
    out += [
        f"{here}/{r['name']}:{r['no']}: {r['why']}" for r in con.execute(
            "SELECT parts.name, bad.no, bad.why FROM bad JOIN parts "
            "ON parts.part = bad.part ORDER BY parts.name, bad.no LIMIT ?",
            (NAMED_MAX,),
        )
    ]
    gone: dict[str, list[str]] = {}
    for r in con.execute("SELECT part, id FROM gone ORDER BY part, id"):
        gone.setdefault(r["part"], []).append(r["id"])
    return out + [_gone(name, ids) for name, ids in list(gone.items())[:NAMED_MAX]]


def _gone(name: str, ids: list[str]) -> str:
    """The word on the lines about the entries `ids` that are gone from a file."""
    n: int = len(ids)
    about: list[str] = [x for x in dict.fromkeys(ids) if x]
    more: str = f" and {len(about) - 5} more" if len(about) > 5 else ""
    return (
        f"{core.parts.DIR_REL}/{name}: {n} line{'s' * (n != 1)} that stood there "
        f"{'is' if n == 1 else 'are'} gone ({', '.join(about[:5])}{more}): changed "
        "by hand, or did an older copy come back? rk migrate --from FILE takes in what "
        f"FILE has more, for example a file in {core.merge.COPIES_REL}/"
    )
