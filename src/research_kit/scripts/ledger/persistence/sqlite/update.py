"""What changed in the files goes into the index, entry by entry."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl, sqlite


class Move(NamedTuple):
    """An entry that needs another number, since an earlier one has it."""

    uid: str
    old: str
    new: str
    title: str
    seen: str  # its last line, for the line that moves it


class Doubles(ledger.errors.DuplicateId):
    """Entries that have one number."""

    def __init__(self, twice: dict[str, list[str]], moves: list[Move]) -> None:
        """`twice`: number -> its entries, the one that was added first in front;
        `moves`: what gives each of the others a number of its own."""
        super().__init__(
            f"{ledger.constants.DIR_REL}: duplicate id {', '.join(twice)}; "
            f"{ledger.errors.fix_hint()}"
        )
        self.twice: dict[str, list[str]] = twice
        self.moves: list[Move] = moves


# ---- what changed -------------------------------------------------------------------
class _Change:
    """What is new in the files since they were indexed, put into the index."""

    def __init__(
        self, con: sqlite3.Connection, repo: Path, project_id: str, fts: bool
    ) -> None:
        """`fts`: the full-text table can be filled."""
        self.con: sqlite3.Connection = con
        self.repo: Path = repo
        self.project: str = project_id
        self.fts: bool = fts
        self.before: sqlite.lines.Moves = sqlite.lines.moved(con)
        self.touched: set[str] = set()  # the entries to be folded again
        # second -> lines (hash -> time, entry, sum) that may have another number now
        self.found: dict[int, dict[int, tuple[float, str, str]]] = {}
        self.lost: dict[int, str] = {}  # a line that left a file -> that file
        # file -> (entry, time) of its new lines: a lost one of these was only changed
        self.newer: dict[str, set[tuple[str, float]]] = {}
        self.disk: dict[str, tuple[int, int]] = {}  # file -> size, time

    def run(self) -> str:
        """Takes in every file that is not as it was; how, as `index.sync` says it."""
        # first: a line comes into the ledger before it comes among these
        mine: list[bytes] = sqlite.check.written_here(self.repo, self.project)[1]
        disk = self.disk = jsonl.weekly.week_files(self.repo)
        have: dict[str, sqlite3.Row] = {
            r["name"]: r for r in self.con.execute("SELECT * FROM parts")
        }
        again: set[str] = {
            name for name, kits in _of_newer(self.con).items()
            if not all(map(ledger.errors.is_newer, kits))
        }
        how: str = "tail"
        for name in sorted({*have, *disk}):
            old: sqlite3.Row | None = have.get(name)
            now: tuple[int, int] | None = disk.get(name)
            same: bool = old is not None and (old["size"], old["mtime"]) == now
            if same and name not in again:
                continue
            if old is None or now is None or name in again:
                self._anew(name, old, now)
            elif self._grown(old, now):
                continue
            elif not self._touched(old, now):
                self._anew(name, old, now)
            how = "part"
        self._lose()
        for sec in sorted(self.found):
            self._number(sec)
        self._refold()
        if how != "tail":
            self._miss(mine)
        return how

    def _miss(self, mine: list[bytes]) -> None:
        """Those of the lines `mine` of this computer that stand in no file are gone,
        also when this index never saw them there: it may be new, or another program
        held it meanwhile. Not those that stand there changed by hand, nor those that
        another branch or a stash holds: a branch switch takes lines away on purpose."""
        lines: dict[bytes, core.change.Event] = {
            x: ev for x in mine if not sqlite.lines.holds(self.con, x)
            and not self._is_changed(ev := json.loads(x))
        }
        week: dict[bytes, str] = {
            x: jsonl.weekly.week_name(str(ev["ts"])) for x, ev in lines.items()
        }
        if lines:
            for x in project.git_call.git_added_lines(self.repo, sorted({
                f"{ledger.constants.DIR_REL}/{name}" for name in week.values()
            })):
                lines.pop(x, None)
        if not lines:
            return
        here: list[bytes] = [
            x for name in sorted(set(week.values())) for x in self._standing(name)
        ]
        there: set[bytes] = lines.keys() & set(here)
        # `_lose` knows a line by its bytes only
        self.con.executemany(
            "DELETE FROM gone WHERE hash = ?",
            [(sqlite.check.line_hash(x),) for x in there],
        )
        for x in lines.keys() - there:
            ev: core.change.Event = lines[x]
            r: sqlite3.Row | None = self.con.execute(
                "SELECT id FROM entries WHERE uid = ?", (sqlite.check.own_uid(ev),)
            ).fetchone()
            eid: object = ev["id"] if r is None else r["id"]
            self.con.execute(
                "INSERT OR IGNORE INTO gone VALUES (?, ?, ?)",
                (sqlite.check.line_hash(x), week[x], eid),
            )

    def _is_changed(self, ev: core.change.Event) -> bool:
        """A line about the entry and of the time of `ev` was changed by hand."""
        return self.con.execute(
            "SELECT 1 FROM lines JOIN places ON places.hash = lines.hash JOIN bad "
            "ON bad.part = places.part AND bad.no = places.no "
            "WHERE lines.uid = ? AND lines.at = ? AND bad.why = ?",
            (sqlite.check.own_uid(ev), core.change.time_of(ev), sqlite.check.BY_HAND),
        ).fetchone() is not None

    def _standing(self, name: str) -> list[bytes]:
        """All lines of the file `name`, also those that do not count: they are of a
        kind that only a newer rk reads, or the file names another project."""
        now: tuple[int, int] | None = self.disk.get(name)
        return jsonl.weekly.lines_in(self._bytes(name, now)) if now else []

    # ---- files -> places

    def _bytes(self, name: str, now: tuple[int, int]) -> bytes:
        """The file `name` as it was when it had the size and time `now`. Other sessions
        put whole lines behind the others all day: what came since is left to the next
        look. `Changed` when it is another file by now."""
        size: int = now[0]
        try:
            data: bytes = (self.repo / ledger.constants.DIR_REL / name).read_bytes()
        except FileNotFoundError:
            raise sqlite.lines.Changed(name) from None
        except OSError as err:
            raise jsonl.weekly.Unreadable(err) from None
        before: bytes = data[:size]
        grown: bool = len(data) > size and before[-1:] in (b"", b"\n")
        if len(data) != size and not grown:
            raise sqlite.lines.Changed(name)
        return before

    def _grown(self, old: sqlite3.Row, now: tuple[int, int]) -> bool:
        """The file only got more lines at its end: takes those in."""
        at: int = old["indexed"]
        if now[0] <= at or not at or old["why"]:
            return False
        data: bytes = self._bytes(old["name"], now)
        if data[at - 1:at] != b"\n" or sqlite.check.guard(data[:at]) != old["guard"]:
            return False
        self.con.execute(  # the last line, which was not finished
            "DELETE FROM bad WHERE part = ? AND no > ?", (old["part"], old["lines"])
        )
        found: sqlite.check.Found = sqlite.check.Found(self.project, old["lines"])
        end: int = at + found.read(data[at:], at)
        self._keep(old["part"], found, {})
        self.con.execute(
            "UPDATE parts SET size = ?, mtime = ?, indexed = ?, guard = ?, lines = ? "
            "WHERE part = ?",
            (*now, end, sqlite.check.guard(data[:end]), found.no, old["part"]),
        )
        return True

    def _touched(self, old: sqlite3.Row, now: tuple[int, int]) -> bool:
        """The file has the bytes that are indexed and only another time, as after a
        copy of the project: keeps that time. To read the lines of every file again
        takes longer than a prompt waits, and each prompt would begin anew."""
        if not old["indexed"] == old["size"] == now[0] or (
            sqlite.check.guard(self._bytes(old["name"], now)) != old["guard"]
        ):
            return False
        self.con.execute(
            "UPDATE parts SET mtime = ? WHERE part = ?", (now[1], old["part"])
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
        found: sqlite.check.Found = sqlite.check.Found(self.project)
        if now is not None:
            self._read(part, name, now, found)
        self._keep(part, found, was)
        here: set[int] = {x.hash for x in found.lines}
        self.lost.update((h, name) for h in was if h not in here)
        self.newer[name] = {  # an old line has no sum that tells of a change
            (sqlite.check.own_uid(x.ev), x.at)
            for x in found.lines if x.hash not in was and "sum" in x.ev
        }

    def _read(
        self, part: int, name: str, now: tuple[int, int], found: sqlite.check.Found
    ) -> None:
        """Reads the whole file into `found`, when it is this project's."""
        data: bytes = self._bytes(name, now)
        fault: jsonl.weekly.Fault | None = jsonl.weekly.fault(data, self.project, name)
        counts: bool = fault is None or fault.counts
        # without a line in it nobody can say yet whose file it is
        end: int = found.read(data, 0) if counts and data.strip() else 0
        self.con.execute("INSERT INTO parts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
            part, name, *now, end, sqlite.check.guard(data[:end]), found.no,
            fault.why if fault else "", int(counts),
        ))

    def _keep(self, part: int, found: sqlite.check.Found, was: dict[int, int]) -> None:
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
                self.found.setdefault(int(x.at), {})[x.hash] = (
                    x.at,
                    sqlite.check.own_uid(x.ev),
                    x.sum,
                )
        moves: list[tuple[object, ...]] = [
            (
                x.hash,
                sqlite.check.own_uid(x.ev),
                x.ev["id"],
                sqlite.check.renumber_to(x.ev),
                x.ev["ts"],
                x.at,
                core.change.old_id(x.ev),
            )
            for x in found.lines
            if x.ev["ev"] == "renumber"
        ]
        self.con.executemany(
            "INSERT OR IGNORE INTO moves VALUES (?, ?, ?, ?, ?, ?, ?)", moves
        )

    # ---- places -> lines

    def _lose(self) -> None:
        """Lines that left a file: those that now stand in none are gone."""
        con: sqlite3.Connection = self.con
        standing: dict[str, set[int]] = {  # they may only not count any more
            name: {sqlite.check.line_hash(x) for x in self._standing(name)}
            for name in set(self.lost.values())
        }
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
            changed: bool = (r["uid"], r["at"]) in self.newer[name]
            if h not in standing[name] and not changed:
                con.execute(
                    "INSERT OR IGNORE INTO gone VALUES (?, ?, ?)",
                    (h, name, r["id"] or ""),
                )

    def _place(self, line: int) -> tuple[str, int, str]:
        """(week, number in the file, file) of the first place where a line stands. The
        week first: one moment lies in two of them when it was written in two time
        zones."""
        week, no, name = self.con.execute(
            "SELECT substr(parts.name, 1, ?) AS week, places.no, parts.name "
            "FROM places JOIN parts ON parts.part = places.part "
            "WHERE places.hash = ? ORDER BY week, places.no, parts.name LIMIT 1",
            (len("2026/12-W52"), line),
        ).fetchone()
        return week, no, name

    def _number(self, sec: int) -> None:
        """Numbers the lines of one second; what has another number now is folded
        again."""
        low: int = sec << sqlite.check.RANK_BITS
        was: dict[int, int] = {}
        lines: dict[int, tuple[float, str, str]] = {}
        for r in self.con.execute(
            "SELECT * FROM lines WHERE line BETWEEN ? AND ?",
            (low, low + (1 << sqlite.check.RANK_BITS) - 1),
        ):
            was[r["hash"]] = r["line"]
            lines[r["hash"]] = r["at"], r["uid"], r["sum"]
        lines.update(self.found[sec])
        order: list[int] = list(lines)
        if len(order) > 1:
            order.sort(key=lambda h: (lines[h][0], self._place(h)))
        new: list[tuple[int, int, str, float, str]] = [
            (n, h, lines[h][1], lines[h][0], lines[h][2])
            for n, h in enumerate(order, low) if was.get(h) != n
        ]
        self.con.executemany("DELETE FROM lines WHERE hash = ?", [(x[1],) for x in new])
        self.con.executemany("INSERT INTO lines VALUES (?, ?, ?, ?, ?)", new)
        self.touched.update(x[2] for x in new)

    # ---- lines -> entries

    def _refold(self) -> None:
        """Makes the rows of the `touched` entries anew from their lines."""
        con: sqlite3.Connection = self.con
        con.execute("DELETE FROM gone WHERE hash IN (SELECT hash FROM places)")
        now: sqlite.lines.Moves = sqlite.lines.moved(con)
        other: set[str] = {
            uid for uid in {*now, *self.before} if now.get(uid) != self.before.get(uid)
        }
        self.touched |= other
        if not self.touched:
            return
        events: list[core.change.Line] = self._events()
        numbers: dict[str, tuple[int, str]] = sqlite.lines.entry_numbers(events, now)
        if naming := self._naming(other, numbers):
            self.touched |= naming
            events = self._events()
            numbers = sqlite.lines.entry_numbers(events, now)
        self._refuse_doubles(events, numbers)
        made: sqlite.lines.Folded = sqlite.lines.folded(
            events,
            now,
            numbers,
            sqlite.lines.known_numbers(con, events, now, numbers, self.touched),
        )
        chained: bool = self._in_force()
        cited: set[str] = self._clear() | set(made.state)
        cited |= sqlite.transform.write_rows(con, made.state, {
            eid: sqlite.transform.Key(add, uid) for uid, (add, eid) in numbers.items()
        }, made.rows, self.fts)
        con.executemany("INSERT INTO names VALUES (?, ?)", sorted(made.names))
        con.executemany("INSERT INTO orphans VALUES (?, ?)", made.orphans.items())
        con.executemany("INSERT INTO twice VALUES (?, ?, ?, ?)", made.twice)
        sqlite.transform.recount(con, sorted(cited))
        if chained or self._in_force():  # the chains are made of nothing else
            sqlite.transform.rechain(con)

    def _in_force(self) -> bool:
        """One of the `touched` entries is, by its row, a decision in force."""
        return any(
            self.con.execute(
                "SELECT 1 FROM entries WHERE uid = ? AND inforce = 1", (uid,)
            ).fetchone() for uid in self.touched
        )

    def _naming(
        self, other: set[str], numbers: dict[str, tuple[int, str]]
    ) -> set[str]:
        """The entries that are not `touched` and name one with another number now: one
        of `other`, or a touched one whose row has not its number in `numbers`."""
        renumbered: set[str] = set(other)
        for uid in self.touched - other:
            row: sqlite3.Row | None = self.con.execute(
                "SELECT id FROM entries WHERE uid = ?", (uid,)
            ).fetchone()
            now: str | None = numbers[uid][1] if uid in numbers else None
            if now != (None if row is None else row["id"]):
                renumbered.add(uid)
        return {
            r["src"] for uid in renumbered
            for r in self.con.execute("SELECT src FROM names WHERE dst = ?", (uid,))
        } - self.touched

    def _events(self) -> list[core.change.Line]:
        """All lines of the `touched` entries, in the order of their numbers. With one
        stage come all of them, since a claim ends the one on another stage."""
        with sqlite.lines.Reader(self.con, self.repo) as reader:
            events: list[core.change.Line] = reader.of(self.touched)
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
        self, events: list[core.change.Line], numbers: dict[str, tuple[int, str]]
    ) -> None:
        """`Doubles` when two of the entries `numbers`, or one of them and one that was
        not touched, have one number."""
        times: dict[int, float] = {
            n: core.change.time_of(ev) or 0.0 for n, ev in events if ev["ev"] == "add"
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
        self, twice: dict[str, list[str]], events: list[core.change.Line],
        numbers: dict[str, tuple[int, str]],
    ) -> list[Move]:
        """A free number for every entry of `twice` but the first of each: one that no
        entry has or had."""
        con: sqlite3.Connection = self.con
        used: set[str] = {eid for _, eid in numbers.values()}
        used.update(str(ev["id"]) for _, ev in events)
        used |= sqlite.check.used_numbers(con)
        # the highest of each prefix will do, and there may be many entries
        used.update(r["id"] for r in con.execute(
            "SELECT id, max(num) FROM entries GROUP BY prefix"
        ))
        titles: dict[str, str] = {}
        for _, ev in events:
            f: object = ev["f"]
            if ev["ev"] == "add" and isinstance(f, dict):
                titles[sqlite.check.own_uid(ev)] = str(f.get("title"))
        out: list[Move] = []
        for old, uids in twice.items():
            for uid in uids[1:]:
                new: str = entry_types.naming.next_id(used, old.split("-")[0])
                used.add(new)
                for r in con.execute("SELECT title FROM entries WHERE uid = ?", (uid,)):
                    titles.setdefault(uid, r["title"])  # one that was there before
                seen: str = con.execute(
                    "SELECT sum FROM lines WHERE uid = ? ORDER BY line DESC", (uid,)
                ).fetchone()["sum"]
                out.append(Move(uid, old, new, titles[uid], seen))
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
            self.fts = sqlite.transform.clear_fts(con, [rid for rid, _ in old])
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
        con.executemany("DELETE FROM twice WHERE uid = ?", uids)
        return cited


# ---- what the index asks for ---------------------------------------------------------
def unchanged(con: sqlite3.Connection, repo: Path) -> bool:
    """Every file has the size and the time that it had when it was indexed."""
    return jsonl.weekly.week_files(repo) == {
        r["name"]: (r["size"], r["mtime"])
        for r in con.execute("SELECT name, size, mtime FROM parts")
    }


def waits(meta: dict[str, str]) -> bool:
    """An older rk left out lines of a newer one, and this rk is new enough to read
    some: the files themselves do not change by an update. `meta` as for `update`."""
    return not all(ledger.errors.is_newer(x) for x in meta.get("newer", "").split())


def _of_newer(con: sqlite3.Connection) -> dict[str, set[str]]:
    """File -> the versions of rk that wrote those of its lines which were left out as
    lines of a newer one."""
    out: dict[str, set[str]] = {}
    for r in con.execute(
        "SELECT parts.name, bad.why FROM bad JOIN parts ON parts.part = bad.part "
        "WHERE substr(bad.why, 1, ?) = ?",
        (len(sqlite.check.NEWER), sqlite.check.NEWER),
    ):
        kit: str = r["why"].removeprefix(sqlite.check.NEWER).partition(":")[0]
        out.setdefault(r["name"], set()).add(kit)
    return out


def update(
    con: sqlite3.Connection, repo: Path, project_id: str, meta: dict[str, str]
) -> str:
    """Brings the rows up to the weekly files of `project`, inside the caller's write
    transaction; what that took, as `index.sync` says it. `meta`: what the index says
    of itself."""
    first: bool = meta.get("project") != project_id
    if first and "project" in meta:  # another project was in this place
        con.execute("DELETE FROM gone")
    change: _Change = _Change(
        con, repo, project_id,
        sqlite.database.clear(con) if first else meta.get("fts") == "1",
    )
    how: str = change.run()
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", (
        ("fts", str(int(change.fts))),
        ("newer", " ".join(sorted(set().union(*_of_newer(con).values())))),
    ))
    return "rebuild" if first else how
