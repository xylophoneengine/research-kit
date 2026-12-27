"""Which lines of the files count, and which are damaged or gone."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Collection
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl

# ponytail: a million lines in one second at most; more would run into the next second
RANK_BITS: int = 20
LAST_S: int = 1 << 33  # a line number has 53 bits then, what a number in a page holds
NAMED_MAX: int = 5  # so many lines of trouble are named, of each kind

NUMBER_RE: re.Pattern[bytes] = re.compile(rb'"([A-Z]{1,3}-[1-9]\d{0,8})"')
NO_LINE: str = "not a line of the ledger; only this line is left out"
GIT_MARK: str = (
    "a conflict mark of git, no entry is wrong; only this line is left out (rk doctor "
    "says how it goes)"
)

# with diff3 there is a fourth one
GIT_MARK_RE: re.Pattern[bytes] = re.compile(rb"(<{7}|\|{7}|>{7})( .*)?|={7}")
UNFINISHED: str = (
    "the last line is not finished (a sync service still at work, or the power went); "
    "only this line is left out"
)
BY_HAND: str = "somebody changed this line; it counts as it is now"
# an rk that learns to read such a change raises SCHEMA: the line counts already
UNREAD: str = (
    "rk cannot read how it changes {}; the rest of the line counts (a newer rk may "
    "have written it: update research-kit)"
)
FOREIGN: str = "it says that it is another project's ledger"
NEWER: str = "written by a newer rk, kit "  # then its version and a colon


# ---- reading a file -----------------------------------------------------------------
class _Line(NamedTuple):
    """A line that counts, where it stands in a file."""

    no: int  # from 1
    off: int
    size: int
    hash: int
    at: float  # its time in seconds
    sum: str  # `persistence.jsonl.line.sum_of`
    ev: core.change.Event


def line_hash(line: bytes) -> int:
    """The name of a line, made of its bytes without the line end; 8 bytes, as SQLite
    holds them."""
    digest: bytes = hashlib.blake2b(line, digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def guard(data: bytes) -> bytes:
    """What tells whether the indexed bytes are still the same: all of them, since a
    line may be changed in the middle while another one is written at the end."""
    return hashlib.blake2b(data, digest_size=16).digest()


def event(line: bytes) -> core.change.Event:
    """What a line says, with a ? for each half character, which an older rk took."""
    return jsonl.line.readable(line, [(1, json.loads(line))])[0][1]


def own_uid(ev: core.change.Event) -> str:
    """The fixed id of the entry that a line is about."""
    return core.change.line_ids(ev)[str(ev["id"])]


def renumber_to(move: core.change.Event) -> str:
    """The number that a renumber line gives; "" when it says none."""
    f: object = move["f"]
    return str(f.get("to", "")) if isinstance(f, dict) else ""


def _try(ev: core.change.Event) -> None:
    """Puts the line `ev` alone into an entry, an open stage, which takes every kind of
    line; an error when it cannot count."""
    eid: str = str(ev["id"])
    stage: core.entry.Entry = core.entry.Entry(
        eid, "stage", "", "open", "", "", "", [], [], "", "", {}, []
    )
    if ev["ev"] == "renumber":
        to: str = renumber_to(ev)
        if not ledger.constants.ID_RE.match(to) or (
            core.change.num(to) <= core.change.num(eid)
        ):
            raise ValueError("no higher number")
        # an older one has `lines` too, which nothing here reads
        ev = {**ev, "f": {"to": to}}
    entry_types.fold.fold_as_given([(0, ev)], {} if ev["ev"] == "add" else {eid: stage})


def _fault(ev: object) -> str:
    """Why `ev` does not count as a line of the ledger; "" when it does. What a newer rk
    wrote is not called damaged."""
    why: str = _misread(ev)
    if why and isinstance(ev, dict) and ledger.errors.is_newer(ev.get("kit")):
        return f"{NEWER}{ev['kit']}: update research-kit; only this line is left out"
    return why


def _misread(ev: object) -> str:
    """Why this rk cannot read `ev` as a line of the ledger, whoever wrote it."""
    if not isinstance(ev, dict) or not isinstance(ev.get("f"), dict):
        return NO_LINE
    if kind := core.change.unknown_kind(ev):
        return (
            f"a line of the kind {kind!r}, which this rk does not know: update "
            "research-kit; only this line is left out"
        )
    at: float | None = core.change.time_of(ev)
    if at is None or not 0 <= at < LAST_S:
        return NO_LINE
    if str(ev.get("id")) not in core.change.line_ids(ev):
        return NO_LINE
    try:
        _try(ev)
    except (ledger.errors.LedgerError, KeyError, ValueError, TypeError, RecursionError):
        return NO_LINE
    return ""


class Found:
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
                line = line.removeprefix(jsonl.weekly.BOM)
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
            ev: core.change.Event = event(line)
        except (ValueError, RecursionError):
            is_mark: bool = GIT_MARK_RE.fullmatch(line) is not None
            return self._leave_out(self.no, line, GIT_MARK if is_mark else NO_LINE)
        if jsonl.weekly.projects(line):  # it says whose ledger this is
            if not jsonl.weekly.names_project(line, self.project):
                self._leave_out(self.no, line, FOREIGN)
            return None
        if why := _fault(ev):
            return self._leave_out(self.no, line, why)
        if jsonl.line.sum_fits(line) is False:
            self.bad.append((self.no, BY_HAND, ""))
        if unread := core.entry.unread_parts(ev):
            self.bad.append((self.no, UNREAD.format(", ".join(unread)), ""))
        at: float = core.change.time_of(ev) or 0.0
        self.lines.append(_Line(
            self.no, off, len(line), line_hash(line), at, jsonl.line.sum_of(line), ev
        ))
        return None


def used_numbers(con: sqlite3.Connection) -> set[str]:
    """The numbers in lines that are damaged, gone, without the add of their entry or
    that give another number: the entry may come back, and texts name it."""
    return {
        x for r in con.execute(
            "SELECT id FROM orphans UNION SELECT id FROM gone "
            "UNION SELECT ids FROM bad "
            "UNION SELECT old FROM moves UNION SELECT new FROM moves"
        ) for x in r["id"].split(",") if x
    }


def trouble(con: sqlite3.Connection, most: int = NAMED_MAX) -> list[str]:
    """What a command says of damage: `unread`, then the lines that are gone."""
    return unread(con, most) + gone(con, most)


def unread(con: sqlite3.Connection, most: int = NAMED_MAX) -> list[str]:
    """Files that are not read, lines that cannot be read or were changed, and two
    different adds with one fixed id (D-819). A line that is gone is left to `trouble`:
    a branch switch takes lines away on purpose."""
    here: str = ledger.constants.DIR_REL
    out: list[str] = [
        f"{here}/{r['name']}: {r['why']}; its lines "
        f"{'count all the same' if r['counts'] else 'are not read'}"
        for r in con.execute(
            "SELECT name, why, counts FROM parts WHERE why != '' ORDER BY name LIMIT ?",
            (most,),
        )
    ]
    out += [
        f"{here}/{r['name']}:{r['no']}: {r['why']}" for r in con.execute(
            "SELECT parts.name, bad.no, bad.why FROM bad JOIN parts "
            "ON parts.part = bad.part ORDER BY parts.name, bad.no LIMIT ?",
            (most,),
        )
    ]
    out += [
        f'{here}/{r["name"]}:{r["no"]}: this line adds "{r["other"]}" under the fixed '
        f'id of {r["id"]}, which another line added as "{r["title"]}"; rk shows them '
        "as one entry, and no line is lost. Are they two? Then add the hidden one "
        "again with rk add"
        for r in con.execute(
            "SELECT parts.name, min(places.no) AS no, entries.id, twice.title, other "
            "FROM twice JOIN entries ON entries.uid = twice.uid "
            "JOIN lines ON lines.line = twice.line "
            "JOIN places ON places.hash = lines.hash "
            "JOIN parts ON parts.part = places.part "
            "GROUP BY twice.line ORDER BY twice.line LIMIT ?", (most,),
        )
    ]
    return out


def gone(con: sqlite3.Connection, most: int = NAMED_MAX) -> list[str]:
    """As `trouble`, of the lines alone that stood in a file and are gone."""
    return list(lost(con, most))


def lost(
    con: sqlite3.Connection, most: int = NAMED_MAX, but: Collection[int] = ()
) -> dict[str, list[int]]:
    """Each of the words `gone` -> the hashes of the lines it is about, without the
    lines `but`."""
    files: dict[str, dict[int, str]] = {}  # file -> line, the entry that it is about
    for r in con.execute("SELECT part, hash, id FROM gone ORDER BY part, id, hash"):
        if r["hash"] not in but:
            files.setdefault(r["part"], {})[r["hash"]] = r["id"]
    if not files:
        return {}
    path, project = (
        str(con.execute("SELECT value FROM meta WHERE key = ?", (x,)).fetchone()[0])
        for x in ("ledger_path", "project")
    )
    kept, mine = written_here(Path(path).parents[1], project)
    own: set[int] = {line_hash(x) for x in mine}
    return {
        _gone(name, list(lines.values()), kept if own & lines.keys() else ""): (
            list(lines)
        )
        for name, lines in list(files.items())[:most]
    }


def written_here(repo: Path, project: str) -> tuple[str, list[bytes]]:
    """(the file with the last lines that this computer wrote into the weekly ledger
    `project`, those lines)."""
    mark: bytes = jsonl.weekly.marker(project)
    file: Path | None = jsonl.written.wrote_file(repo, mark)
    try:
        data: bytes = file.read_bytes() if file is not None else b""
    except OSError:  # it wrote none yet
        data = b""
    lines: list[bytes] = data.removeprefix(mark).splitlines()
    return str(file), [x for x in lines if jsonl.line.sum_fits(x)]


def _gone(name: str, ids: list[str], kept: str) -> str:
    """The word on the lines about the entries `ids` that are gone from a file. `kept`:
    a file that has the text of some of them, "" without one."""
    n: int = len(ids)
    about: list[str] = [x for x in dict.fromkeys(ids) if x]
    more: str = f" and {len(about) - 5} more" if len(about) > 5 else ""
    return (
        f"{ledger.constants.DIR_REL}/{name}: {n} line{'s' * (n != 1)} that stood there "
        f"{'is' if n == 1 else 'are'} gone ({', '.join(about[:5])}{more}): changed "
        "by hand, did an older copy come back, or is another branch checked out? "
        "rk migrate --from FILE takes in what FILE has more, for example "
        + (f"{kept}, with what this computer wrote" if kept
           else f"a file in {jsonl.weekly.COPIES_REL}/")
    )
