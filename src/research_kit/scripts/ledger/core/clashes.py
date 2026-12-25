"""One number that two computers gave to two entries (T-501, D-642).

A part of the ledger store: __init__.py lists all of them.

Two computers log T-12 before a sync, and git keeps the lines of both. The later
entry gets the next free number through a renumber line; no line is changed. An
entry is known by the line_key of its add, whatever its number: every line says
with `on` which entries it means, so it follows them wherever it stands.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

# the fields, beside `links`, whose ids move with an entry that gets another number, as
# do the records at the end of each sentence of `result` (`records_match`)
ID_FIELDS: tuple[str, ...] = ("stage", "supersedes", "superseded_by", "follows")
ID_LISTS: tuple[str, ...] = (  # several ids as text, "T-5, DB-3" (`ids_of`)
    "then", "fixes", "why_from", "turns", "signed_off"
)
# the command that gives an entry a status, where rk set does not
ENDS_WITH: dict[str, str] = {"done": "close", "dropped": "drop", "shelved": "shelve"}
# the entry a line is about; a text in the line cannot look like it: JSON writes a
# backslash before each quote there
OWN_ID_RE: re.Pattern[bytes] = re.compile(rb'"id"\s*:\s*"([A-Z]+-[0-9]+)"')
# (line number, line, an id in it, the entry rk takes it for, the others it may mean)
Guess = tuple[int, dict[str, object], str, str, list[str]]


# ---- the ids in one line ------------------------------------------------------------


def named_ids(ev: core.model.Event) -> list[str]:
    """The ids a line names as entries: its own, `links`, ID_FIELDS, ID_LISTS and the
    records of a `result` (a note or another text that holds an id does not count)."""
    f: object = ev.get("f")
    if not isinstance(f, dict):
        return []
    links: object = f.get("links")
    found: list[object] = [
        ev.get("id"),
        *(links if isinstance(links, list) else []),
        *(i for k in ID_LISTS for i in core.model.ids_of(f.get(k))),
        *(f.get(k) for k in ID_FIELDS),
        *(
            i
            for x in str(f.get("result", "")).splitlines()
            if (m := core.model.records_match(x))
            for i in ledger.constants.ANY_ID_RE.findall(m[2])
        ),
    ]
    return list(dict.fromkeys(
        x for x in found if isinstance(x, str) and ledger.constants.ID_RE.match(x)
    ))


def on_field(ev: Mapping[str, object]) -> dict[str, str]:
    """`on` of a line; {} for one of an older kit."""
    on: object = ev.get("on")
    return {k: str(v) for k, v in on.items()} if isinstance(on, dict) else {}


def reread(ev: core.model.Event, now: dict[str, str]) -> core.model.Event:
    """`ev` with other numbers (old -> new) wherever it names entries (`named_ids`)."""

    def new(x: object) -> object:
        """The number of now for an id; any other value as it is."""
        return now.get(x, x) if isinstance(x, str) else x

    f: object = ev["f"]
    assert isinstance(f, dict)
    out: dict[str, object] = {k: new(v) if k in ID_FIELDS else v for k, v in f.items()}
    if isinstance(f.get("links"), list):
        out["links"] = [new(x) for x in f["links"]]
    for k in ID_LISTS:
        if ids := core.model.ids_of(f.get(k)):
            out[k] = ", ".join(now.get(i, i) for i in ids)
    if f.get("result"):
        said: list[str] = str(f["result"]).splitlines()
        out["result"] = "\n".join(_reread_records(x, now) for x in said)
    return {**ev, "id": new(ev["id"]), "f": out}


def _reread_records(sentence: str, now: dict[str, str]) -> str:
    """One line of a `result` with other numbers in its records; the words before them
    are text and stay."""
    m: re.Match[str] | None = core.model.records_match(sentence)
    if m is None:
        return sentence
    ids: str = ledger.constants.ANY_ID_RE.sub(lambda i: now.get(i[0], i[0]), m[2])
    return sentence[:m.start(2)] + ids + sentence[m.end(2):]


def move_of(n: int, ev: core.model.Event) -> tuple[str, str, list[str]]:
    """(old number, new number, line keys) of a renumber line. The first key is that
    of the moved entry's add, the others those of lines without `on` that mean it. A
    line of weekly files has no keys and names the entry in `ids`."""
    old: object = ev.get("id")
    f: object = ev.get("f")
    to, lines = (f.get("to"), f.get("lines")) if isinstance(f, dict) else (None, None)
    if lines is None and (entry := core.parts.line_ids(ev).get(str(old))):
        lines = [entry]
    if not (
        isinstance(old, str)
        and ledger.constants.ID_RE.match(old)
        and isinstance(to, str)
        and ledger.constants.ID_RE.match(to)
        and core.model.num(to) > core.model.num(old)
        and isinstance(lines, list)
        and lines
        and all(isinstance(x, str) for x in lines)
    ):
        raise core.model.bad_line(
            n, 'a renumber line needs an id, a higher id in "to" and line keys in '
            '"lines"', core.model.hint_for(ev.get("kit"))
        )
    return old, to, lines


# ---- reading: each line under the numbers of now ------------------------------------


class _Moves:
    """What the renumber lines of a ledger say. An entry is named by its `entry_key`.
    Of two lines that move one entry from the same number (both computers repaired),
    the earlier one counts."""

    def __init__(
        self, rows: list[core.model.Line], renumber: list[core.model.Line]
    ) -> None:
        """Reads the lines `renumber` of the ledger `rows`; refuses a broken one."""
        self.step: dict[tuple[str, str], str] = {}  # (entry, a number) -> the next one
        # (line without `on`, id in it) -> entry
        self.means: dict[tuple[str, str], str] = {}
        # entry -> every number it had on some computer
        self.had: dict[str, set[str]] = {}
        for n, ev in sorted(renumber, key=lambda x: core.model.sort_key(x[1])):
            old, to, lines = move_of(n, ev)
            entry: str = lines[0][:ledger.constants.ON_HEX]
            self.step.setdefault((entry, old), to)
            for key in lines:
                self.means.setdefault((key, old), entry)
            self.had.setdefault(entry, set()).update((old, to))
        self.now: dict[str, str] = {x: self._last(x) for x in self.had}
        # numbers an entry moved away from
        self.left: set[str] = {old for _, old in self.step}
        # entries added under one of them, moved or not -> (that number, session)
        self.stay: dict[str, tuple[str, object]] = {
            core.model.entry_key(ev): (str(ev["id"]), ev.get("sid"))
            for _, ev in rows
            if ev.get("ev") == "add" and str(ev.get("id")) in self.left
        }

    def _last(self, entry: str) -> str:
        """The number `entry` has now: from the one of its add, the lowest since a
        number only goes up, step by step."""
        number: str = min(self.had[entry], key=core.model.num)
        while (entry, number) in self.step:
            number = self.step[entry, number]
        return number

    def as_change(self, n: int, ev: core.model.Event) -> core.model.Event:
        """A renumber line as a change of the moved entry, f {"was": "T-12 until
        <time>"} (`numbers_before` reads it)."""
        entry: str = move_of(n, ev)[2][0][:ledger.constants.ON_HEX]
        now: str = self.now[entry]
        was: str = ", ".join(sorted(self.had[entry] - {now}, key=core.model.num))
        return {
            **ev, "id": now, "on": {now: entry},
            "f": {"was": f"{was} until {ev.get('ts')}"},
        }

    def reread(
        self, n: int, ev: core.model.Event, guessed: list[Guess] | None
    ) -> core.model.Event:
        """Any other line, under the numbers its entries have now. `guessed` as in
        `renumbered`."""
        on: dict[str, str] = on_field(ev)
        if ev.get("ev") == "add" and str(ev.get("id")) in self.left:
            # it makes this entry, whatever its `on` says: else a line edited by hand
            # keeps a number it was moved from, and each command moves it once more
            on[str(ev["id"])] = core.model.entry_key(ev)
        new: dict[str, str] = {}
        for x in named_ids(ev):
            entry: str = on.get(x, "")
            if x in self.left and entry not in self.now and entry not in self.stay:
                entry = self.means.get((core.model.line_key(ev), x), "")
                if guessed is not None and (ev["ev"], ev["id"]) != ("add", x):
                    here: str = self.now.get(entry, x)
                    if others := self._others(ev, x, here):
                        guessed.append((n, ev, x, here, others))
            if entry in self.now:
                new[x] = self.now[entry]
        return reread(ev, new) if new else ev

    def _others(self, ev: core.model.Event, x: str, here: str) -> list[str]:
        """The entries beside `here` that the id `x` in the line `ev` may mean, by
        their numbers of now; [] when the session of `ev` logged `here` alone."""
        may: dict[str, object] = {  # entry (number of now) -> its session
            self.now.get(k, x): sid for k, (i, sid) in self.stay.items() if i == x
        }
        others: list[str] = [i for i in may if i != here]
        sid: object = ev.get("sid") or None
        sure: bool = sid is not None and may.get(here) == sid
        return [] if sure and sid not in map(may.get, others) else others


def renumbered(
    rows: list[core.model.Line], guessed: list[Guess] | None = None
) -> list[core.model.Line]:
    """`rows` as the renumber lines among them say, wherever they stand: each line
    under the number its entries have now; a renumber line itself becomes a change of
    the moved entry (`_Moves`). `guessed` gets the lines that do not say (`on`) which
    entry they mean, when their session is not that of the entry they count for
    alone."""
    renumber: list[core.model.Line] = [x for x in rows if x[1].get("ev") == "renumber"]
    if not renumber:
        return rows
    moves: _Moves = _Moves(rows, renumber)
    return [
        (
            n,
            moves.as_change(n, ev)
            if ev.get("ev") == "renumber"
            else moves.reread(n, ev, guessed),
        )
        for n, ev in rows
    ]


def holders_of(state: core.model.State, number: str) -> list[str]:
    """The entries that have or had `number`, as their numbers of now, the one that has
    it first."""
    return [
        *([number] if number in state else []),
        *(e.id for e in state.values()
          if "was" in e.extra and number in core.model.numbers_before(e)),
    ]  # fmt: skip


def numbers_in(
    raw: bytes, numbers: Iterable[str]
) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """What the ledger `raw` says of the entries that were added under one of
    `numbers`: ({entry: its number}, {(entry, a number it moved away from)}), an entry
    by the start of its line_key. Reads no other line: every commit holds a ledger."""
    some: re.Pattern[bytes] = re.compile(
        b'"(?:renumber|' + "|".join(numbers).encode("ascii") + b')"'
    )
    text: bytes = b"\n".join(x for x in raw.split(b"\n") if some.search(x))
    rows: list[core.model.Line] = [
        x
        for x in core.model.numbered_lines(text) if x[1].get("ev")
        in ("add", "renumber")
    ]
    at: dict[str, str] = {
        core.model.entry_key(old): str(new["id"])
        for (_, old), (_, new) in zip(rows, renumbered(rows)) if old["ev"] == "add"
    }
    moves: list[tuple[str, str, list[str]]] = [
        move_of(n, ev) for n, ev in rows if ev["ev"] == "renumber"
    ]
    return at, {(lines[0][:ledger.constants.ON_HEX], old) for old, _, lines in moves}


def lines_about(raw: bytes, ids: Iterable[str]) -> bytes:
    """Those lines of the ledger `raw` that say all about the entries `ids`, for
    core.store.parse: theirs, the renumber lines, and the lines of every number that an
    entry moved away from. It may hold lines of other entries. Parses none of them."""
    rows: list[tuple[str, bytes]] = [
        (m[1].decode("ascii"), x)
        for x in raw.split(b"\n") if (m := OWN_ID_RE.search(x))
    ]
    wanted: set[str] = {*ids, *(i for i, x in rows if b'"renumber"' in x)}
    return b"\n".join(x for i, x in rows if i in wanted)


# ---- repairing: the lines that give each entry a number of its own ------------------


def repair_lines(
    rows: list[core.model.Line], who: str
) -> tuple[list[core.model.Event], list[str]]:
    """The renumber lines that leave each entry of the ledger `rows` a number of its
    own, with a receipt for each. The earlier entry keeps the number."""
    now: list[core.model.Line] = renumbered(rows)
    adds, used = _numbers(rows, now)
    out: list[core.model.Event] = []
    said: list[str] = []
    for old, at in adds.items():
        if len(at) < 2:
            continue
        lines: dict[int, list[str]] = _lines_of(rows, now, old, at)
        first, *later = sorted(at, key=lambda i: core.model.sort_key(rows[i][1]))
        seen: set[str] = {lines[first][0]}
        for i in later:
            if lines[i][0] in seen:
                continue
            seen.add(lines[i][0])
            to: str = core.model.next_id(used, old.split("-")[0])
            used.add(to)
            f: object = rows[i][1].get("f")
            title: object = f.get("title") if isinstance(f, dict) else ""
            move: dict[str, object] = {"to": to, "lines": lines[i]}
            out.append(core.model.make_event(who, "renumber", old, move))
            said.append(moved_line([old], title, to))
    return out, said


def _numbers(
    rows: list[core.model.Line], now: list[core.model.Line]
) -> tuple[dict[str, list[int]], set[str]]:
    """(number of now -> the places of its adds in `rows`, every number that some line
    has or had). `now`: the `rows` as `renumbered` reads them."""
    adds: dict[str, list[int]] = {}
    used: set[str] = set()
    for i, ((n, raw), (_, ev)) in enumerate(zip(rows, now)):
        used.add(str(raw.get("id")))
        if raw.get("ev") == "renumber":
            used.add(move_of(n, raw)[1])
        elif raw.get("ev") == "add":
            adds.setdefault(str(ev.get("id")), []).append(i)
    return adds, used


def _lines_of(
    rows: list[core.model.Line], now: list[core.model.Line], old: str, at: list[int]
) -> dict[int, list[str]]:
    """The places `at` of the adds that share the number `old` -> the keys of the lines
    that go with each: the add, and those that do not say (`on`) which one they mean or
    name the key of no add."""
    lines: dict[int, list[str]] = {i: [core.model.line_key(rows[i][1])] for i in at}
    here: list[int] = [i for i in at if rows[i][1].get("id") == old]
    entries: set[str] = {core.model.entry_key(rows[i][1]) for i in at}
    for j, (_, raw) in enumerate(rows):
        if (
            not here or j in at or raw.get("ev") == "renumber"
            or old not in named_ids(raw) or old not in named_ids(now[j][1])
            or on_field(raw).get(old) in entries  # it says so itself
        ):
            continue
        lines[_meant(rows, here, j)].append(core.model.line_key(raw))
    return lines


def _meant(rows: list[core.model.Line], here: list[int], j: int) -> int:
    """Which of the adds at the places `here` the line at `j` goes with: the one entry
    its session logged, else the last one before it (`guess_lines` tells those)."""
    sid: object = rows[j][1].get("sid")
    mine: list[int] = [i for i in here if sid and rows[i][1].get("sid") == sid]
    if len(mine) == 1:
        return mine[0]
    return max((i for i in here if i < j), default=here[0])


# ---- what the user reads of it ------------------------------------------------------


def moved_line(numbers: list[str], title: object, now: str) -> str:
    """What the user reads of an entry that had `numbers` and has the number `now`."""
    more: str = f" (for a time {', '.join(numbers[1:])})" if numbers[1:] else ""
    name: str = " ".join(str(title).split())
    return f'two entries were {numbers[0]}: "{name}" (added later) is now {now}{more}'


def guess_lines(
    state: core.model.State, guessed: list[Guess]
) -> dict[str, list[str]]:
    """What the user reads of `guessed` lines (`renumbered`) -> the keys of the lines:
    which entry they count for, which they may mean, and what puts it right. Lines that
    need the same words share them."""

    def name(eid: str) -> str:
        """An entry by its number and title."""
        title: str = " ".join(state[eid].title.split()) if eid in state else "?"
        return f'{eid} "{title[:60]}"'

    out: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for n, ev, number, here, others in guessed:
        meant: str = f"for {name(here)}: if {' or '.join(map(name, others))} was meant"
        do: str = _put_right(ev, number, here, "|".join(others))
        at, keys = out.setdefault((number, meant, do), ([], []))
        at.append(str(n))
        keys.append(f"{core.model.line_key(ev)} {number}")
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


def _put_right(ev: core.model.Event, number: str, here: str, to: str) -> str:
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
