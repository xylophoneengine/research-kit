"""A ledger in one file: read, repaired, its numbers and its project."""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, project
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl


# ---- the fixed id of an entry, and its lines ----------------------------------------
def uids(raw: bytes, events: list[core.change.Line]) -> dict[str, str]:
    """The fixed id of each entry that the ledger lines `raw` add, by its number of now.
    `events` are those lines as `migrations.v0_3_9_to_v0_3_10.old_ledger.parse` gives
    them. The id is made of the
    line as it stands in the file, where a moved entry has its old number."""
    lines: list[bytes] = raw.removeprefix(jsonl.weekly.BOM).split(b"\n")
    return {
        str(ev["id"]): _uid(json.loads(lines[n - 1].strip()))
        for n, ev in events if ev["ev"] == "add"
    }


def _uid(add: core.change.Event) -> str:
    """The fixed id of the entry that the line `add` made: the one it says itself, as
    every line does that was written into weekly files."""
    return core.change.line_ids(add).get(str(add["id"])) or core.change.old_id(add)

# the command that gives an entry a status, where rk set does not
ENDS_WITH: dict[str, str] = {"done": "close", "dropped": "drop", "shelved": "shelve"}


def meant(
    rows: list[core.change.Line],
) -> Iterator[tuple[int, core.change.Event, dict[str, str]]]:
    """Each line of the ledger `rows` as it stands, with the ids in it -> the number
    that the entry it means has now, as `renumbered` reads them."""
    moves: git.old_numbers.Moves = git.old_numbers.Moves(
        rows, [x for x in rows if x[1].get("ev") == "renumber"]
    )
    for n, ev in rows:
        if ev.get("ev") == "renumber":
            old, _, lines = git.old_numbers.move_of(n, ev)
            yield n, ev, {old: moves.now[lines[0][:ledger.constants.ON_HEX]]}
        else:
            new: dict[str, str] = moves.numbers(n, ev, None)
            yield n, ev, {x: new.get(x, x) for x in core.numbers.named_ids(ev)}


# ---- repairing: the lines that give each entry a number of its own ------------------
def repair_lines(
    rows: list[core.change.Line], who: str
) -> tuple[list[core.change.Event], list[str]]:
    """The renumber lines that leave each entry of the ledger `rows` a number of its
    own, with a receipt for each. The earlier entry keeps the number."""
    now: list[core.change.Line] = git.old_numbers.renumbered(rows)
    adds, used = _numbers(rows, now)
    out: list[core.change.Event] = []
    said: list[str] = []
    for old, at in adds.items():
        if len(at) < 2:
            continue
        lines: dict[int, list[str]] = _lines_of(rows, now, old, at)
        first, *later = sorted(at, key=lambda i: core.change.sort_key(rows[i][1]))
        seen: set[str] = {lines[first][0]}
        for i in later:
            if lines[i][0] in seen:
                continue
            seen.add(lines[i][0])
            to: str = entry_types.naming.next_id(used, old.split("-")[0])
            used.add(to)
            f: object = rows[i][1].get("f")
            title: object = f.get("title") if isinstance(f, dict) else ""
            move: dict[str, object] = {"to": to, "lines": lines[i]}
            out.append(project.session.make_event(who, "renumber", old, move))
            said.append(core.numbers.moved_line([old], title, to))
    return out, said


def _numbers(
    rows: list[core.change.Line], now: list[core.change.Line]
) -> tuple[dict[str, list[int]], set[str]]:
    """(number of now -> the places of its adds in `rows`, every number that some line
    has or had). `now`: the `rows` as `renumbered` reads them."""
    adds: dict[str, list[int]] = {}
    used: set[str] = set()
    for i, ((n, raw), (_, ev)) in enumerate(zip(rows, now)):
        used.add(str(raw.get("id")))
        if raw.get("ev") == "renumber":
            used.add(git.old_numbers.move_of(n, raw)[1])
        elif raw.get("ev") == "add":
            adds.setdefault(str(ev.get("id")), []).append(i)
    return adds, used


def _lines_of(
    rows: list[core.change.Line], now: list[core.change.Line], old: str, at: list[int]
) -> dict[int, list[str]]:
    """The places `at` of the adds that share the number `old` -> the keys of the lines
    that go with each: the add, and those that do not say (`on`) which one they mean or
    name the key of no add."""
    lines: dict[int, list[str]] = {i: [core.change.line_key(rows[i][1])] for i in at}
    here: list[int] = [i for i in at if rows[i][1].get("id") == old]
    entries: set[str] = {core.change.entry_key(rows[i][1]) for i in at}
    for j, (_, raw) in enumerate(rows):
        if (
            not here
            or j in at
            or raw.get("ev") == "renumber"
            or old not in core.numbers.named_ids(raw)
            or old not in core.numbers.named_ids(now[j][1])
            or core.numbers.on_field(raw).get(old) in entries  # it says so itself
        ):
            continue
        lines[_meant(rows, here, j)].append(core.change.line_key(raw))
    return lines


def _meant(rows: list[core.change.Line], here: list[int], j: int) -> int:
    """Which of the adds at the places `here` the line at `j` goes with: the one entry
    its session logged, else the last one before it (`guess_lines` tells those)."""
    sid: object = rows[j][1].get("sid")
    mine: list[int] = [i for i in here if sid and rows[i][1].get("sid") == sid]
    if len(mine) == 1:
        return mine[0]
    return max((i for i in here if i < j), default=here[0])


def guess_lines(
    state: core.entry.State, guessed: list[git.old_numbers.Guess],
    places: dict[int, str],
) -> dict[str, list[str]]:
    """What the user reads of `guessed` lines (`renumbered`) -> the keys of the lines:
    which entry they count for, which they may mean, and what puts it right. Lines that
    need the same words share them. `places`: where a line of weekly files stands."""

    def name(eid: str) -> str:
        """An entry by its number and title."""
        title: str = " ".join(state[eid].title.split()) if eid in state else "?"
        return f'{eid} "{title[:60]}"'

    out: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for n, ev, number, here, others in guessed:
        meant: str = f"for {name(here)}: if {' or '.join(map(name, others))} was meant"
        do: str = _put_right(ev, number, here, "|".join(others))
        at, keys = out.setdefault((number, meant, do), ([], []))
        at.append(places.get(n, str(n)))
        keys.append(f"{core.change.line_key(ev)} {number}")
    said: dict[str, list[str]] = {}
    for (number, meant, do), (at, keys) in out.items():
        more: str = f" and {len(at) - 9} more" if len(at) > 9 else ""
        many: bool = len(at) > 1
        said[
            f"line{'s' * many} {', '.join(at[:9])}{more} name{'s' * (not many)} "
            f"{number}, count{'s' * (not many)} {meant}, "
            f"{do.replace('{line}', 'lines' if many else 'line')}"
        ] = keys
    return said


def _put_right(ev: core.change.Event, number: str, here: str, to: str) -> str:
    """The commands that make the line `ev`, which names `number` and counts for the
    entry `here`, count for `to`; "{line}" in it is one line or several."""
    if ev.get("id") != number:
        return f"rk set {ev.get('id')} --link {to}"
    f: object = ev.get("f")
    status: str = str(f.get("status")) if isinstance(f, dict) else ""
    if status in ENDS_WITH:
        return (
            f"rk reopen {here} --note TEXT and rk {ENDS_WITH[status]} {to} --note TEXT"
        )
    return f"rk set {to} says it there (rk show {here}: what the {{line}} changed)"


def all_with_ids(raw: bytes) -> dict[bytes, bytes]:
    """Each line of the old ledger `raw`, in which every entry has a number of its own
    -> the line as weekly files hold it: with the fixed id behind each number, by
    today's reading of the numbers. A line that has ids already stays as it is."""
    found_uids: dict[str, str] = uids(raw, parse(raw))
    lines: list[bytes] = raw.removeprefix(jsonl.weekly.BOM).split(b"\n")
    out: dict[bytes, bytes] = {}
    for n, ev, now in meant(jsonl.line.numbered_lines(raw)):
        line: bytes = lines[n - 1].strip()
        ids: dict[str, str] = {
            x: found_uids[y] for x, y in now.items() if y in found_uids
        }
        out[line] = line if "ids" in ev else with_ids(line, ids)
    return out


def project_of(events: list[core.change.Event]) -> str:
    """The id of a project that moves: from its earliest line, so that every computer
    comes to the same one, wherever git has put that line."""
    return core.change.old_id(min(events, key=core.change.sort_key))


def guessed_project(raw: bytes) -> str:
    """`project_of` the lines in `raw` that can be read; "" without one."""
    events: list[core.change.Event] = []
    for line in jsonl.weekly.lines_in(raw):
        with contextlib.suppress(ValueError, RecursionError):
            ev: object = json.loads(line)
            if isinstance(ev, dict) and jsonl.weekly.week_of(ev):
                events.append(ev)
    return project_of(events) if events else ""


def with_ids(line: bytes, ids: dict[str, str]) -> bytes:
    """The old line `line` with `ids` as its last field. The caller takes the line end
    off, CR too, and gives no line that has `ids` already."""
    return line[:-1] + jsonl.line.IDS[:-1] + json.dumps(ids).encode("ascii") + b"}"


# ---- reading ------------------------------------------------------------------------
def parse(raw: bytes) -> list[core.change.Line]:
    """The lines of a ledger, each entry under the number it has now, in the order of
    their times (`by_time`): the number of a line is its place in the file, and says
    nothing about earlier or later once git has put two computers' lines together."""
    return core.change.by_time(
        jsonl.line.readable(
            raw, git.old_numbers.renumbered(jsonl.line.numbered_lines(raw))
        )
    )


# ---- repairing a number that two entries have ---------------------------------------
def mend(
    fh: BinaryIO, raw: bytes, who: str
) -> tuple[bytes, list[str], core.entry.State]:
    """Under the ledger's lock: appends the renumber lines the ledger `raw` needs; what
    `repaired` gives. Writes nothing into a ledger that is refused with them too."""
    both, said, state = repaired(raw, who)
    if said:
        jsonl.lock.write_whole(fh, both[len(raw):])
        os.fsync(fh.fileno())
    return both, said, state


def repaired(
    raw: bytes, who: str = "rk"
) -> tuple[bytes, list[str], core.entry.State]:
    """(the ledger `raw` with the renumber lines it needs behind it, by `who`, their
    receipts, its entries). Writes nothing; refuses a ledger with a broken line."""
    new, said = repair_lines(jsonl.line.numbered_lines(raw), who)
    raw += line_bytes(raw, new)
    return raw, said, entry_types.fold.fold(parse(raw))


def joined(raw: bytes, own: list[bytes]) -> bytes:
    """The ledger `raw` with the lines `own` behind it."""
    return raw + b"\n" * (not raw.endswith(b"\n")) + b"\n".join(own) + b"\n"


# ---- the new lines ------------------------------------------------------------------
def line_bytes(raw: bytes, new: list[core.change.Event]) -> bytes:
    """What to write behind the ledger `raw` for the lines `new`."""
    data: bytes = "".join(json.dumps(e) + "\n" for e in new).encode("ascii")
    return b"\n" + data if data and raw and not raw.endswith(b"\n") else data
