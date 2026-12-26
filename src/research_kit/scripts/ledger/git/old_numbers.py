"""Entry numbers in the ledgers of old commits, and what they are now."""

from __future__ import annotations

import re
from collections.abc import Iterable

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.persistence import jsonl

# (line number, line, an id in it, the entry rk takes it for, the others it may mean)
Guess = tuple[int, dict[str, object], str, str, list[str]]


def move_of(n: int, ev: core.change.Event) -> tuple[str, str, list[str]]:
    """(old number, new number, line keys) of a renumber line. The first key is that
    of the moved entry's add, the others those of lines without `on` that mean it. A
    line of weekly files has no keys and names the entry in `ids`."""
    old: object = ev.get("id")
    f: object = ev.get("f")
    to, lines = (f.get("to"), f.get("lines")) if isinstance(f, dict) else (None, None)
    if lines is None and (entry := core.change.line_ids(ev).get(str(old))):
        lines = [entry]
    if not (
        isinstance(old, str)
        and ledger.constants.ID_RE.match(old)
        and isinstance(to, str)
        and ledger.constants.ID_RE.match(to)
        and core.change.num(to) > core.change.num(old)
        and isinstance(lines, list)
        and lines
        and all(isinstance(x, str) for x in lines)
    ):
        raise ledger.errors.bad_line(
            n, 'a renumber line needs an id, a higher id in "to" and line keys in '
            '"lines"', ledger.errors.hint_for(ev.get("kit"))
        )
    return old, to, lines


# ---- reading: each line under the numbers of now ------------------------------------
class Moves:
    """What the renumber lines of a ledger say. An entry is named by its `entry_key`.
    Of two lines that move one entry from the same number (both computers repaired),
    the earlier one counts."""

    def __init__(
        self, rows: list[core.change.Line], renumber: list[core.change.Line]
    ) -> None:
        """Reads the lines `renumber` of the ledger `rows`; refuses a broken one."""
        self.step: dict[tuple[str, str], str] = {}  # (entry, a number) -> the next one
        # (line without `on`, id in it) -> entry
        self.means: dict[tuple[str, str], str] = {}
        # entry -> every number it had on some computer
        self.had: dict[str, set[str]] = {}
        for n, ev in sorted(renumber, key=lambda x: core.change.sort_key(x[1])):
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
            core.change.entry_key(ev): (str(ev["id"]), ev.get("sid"))
            for _, ev in rows
            if ev.get("ev") == "add" and str(ev.get("id")) in self.left
        }

    def _last(self, entry: str) -> str:
        """The number `entry` has now: from the one of its add, the lowest since a
        number only goes up, step by step."""
        number: str = min(self.had[entry], key=core.change.num)
        while (entry, number) in self.step:
            number = self.step[entry, number]
        return number

    def as_change(self, n: int, ev: core.change.Event) -> core.change.Event:
        """A renumber line as a change of the moved entry, f {"was": "T-12 until
        <time>"} (`numbers_before` reads it)."""
        entry: str = move_of(n, ev)[2][0][:ledger.constants.ON_HEX]
        now: str = self.now[entry]
        was: str = ", ".join(sorted(self.had[entry] - {now}, key=core.change.num))
        return {
            **ev, "id": now, "on": {now: entry},
            "f": {"was": f"{was} until {ev.get('ts')}"},
        }

    def reread(
        self, n: int, ev: core.change.Event, guessed: list[Guess] | None
    ) -> core.change.Event:
        """Any other line, under the numbers its entries have now. `guessed` as in
        `renumbered`."""
        new: dict[str, str] = self.numbers(n, ev, guessed)
        return core.numbers.reread(ev, new) if new else ev

    def numbers(
        self, n: int, ev: core.change.Event, guessed: list[Guess] | None
    ) -> dict[str, str]:
        """The ids in any other line whose entry got another number -> its number of
        now. `guessed` as in `renumbered`."""
        on: dict[str, str] = core.numbers.on_field(ev)
        if ev.get("ev") == "add" and str(ev.get("id")) in self.left:
            # it makes this entry, whatever its `on` says: else a line edited by hand
            # keeps a number it was moved from, and each command moves it once more
            on[str(ev["id"])] = core.change.entry_key(ev)
        new: dict[str, str] = {}
        for x in core.numbers.named_ids(ev):
            entry: str = on.get(x, "")
            if x in self.left and entry not in self.now and entry not in self.stay:
                entry = self.means.get(
                    (core.change.line_key(ev), x), core.change.line_ids(ev).get(x, "")
                )[:ledger.constants.ON_HEX]
                if guessed is not None and (ev["ev"], ev["id"]) != ("add", x):
                    here: str = self.now.get(entry, x)
                    if others := self._others(ev, x, here):
                        guessed.append((n, ev, x, here, others))
            if entry in self.now:
                new[x] = self.now[entry]
        return new

    def _others(self, ev: core.change.Event, x: str, here: str) -> list[str]:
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
    rows: list[core.change.Line], guessed: list[Guess] | None = None
) -> list[core.change.Line]:
    """`rows` as the renumber lines among them say, wherever they stand: each line
    under the number its entries have now; a renumber line itself becomes a change of
    the moved entry (`Moves`). `guessed` gets the lines that do not say (`on`) which
    entry they mean, when their session is not that of the entry they count for
    alone."""
    renumber: list[core.change.Line] = [x for x in rows if x[1].get("ev") == "renumber"]
    if not renumber:
        return rows
    moves: Moves = Moves(rows, renumber)
    return [
        (
            n,
            moves.as_change(n, ev)
            if ev.get("ev") == "renumber"
            else moves.reread(n, ev, guessed),
        )
        for n, ev in rows
    ]


def holders_of(state: core.entry.State, number: str) -> list[str]:
    """The entries that have or had `number`, as their numbers of now, the one that has
    it first."""
    return [
        *([number] if number in state else []),
        *(e.id for e in state.values()
          if "was" in e.extra and number in core.entry.numbers_before(e)),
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
    rows: list[core.change.Line] = [
        x
        for x in jsonl.line.numbered_lines(text) if x[1].get("ev")
        in ("add", "renumber")
    ]
    at: dict[str, str] = {
        core.change.entry_key(old): str(new["id"])
        for (_, old), (_, new) in zip(rows, renumbered(rows)) if old["ev"] == "add"
    }
    moves: list[tuple[str, str, list[str]]] = [
        move_of(n, ev) for n, ev in rows if ev["ev"] == "renumber"
    ]
    return at, {(lines[0][:ledger.constants.ON_HEX], old) for old, _, lines in moves}


def own_ids(raw: bytes, numbers: Iterable[str] = ()) -> dict[str, str]:
    """Line key -> lasting id, the start of each, of those adds of `numbers` (none
    given: of all) in the ledger `raw` that say their id: the two differ where an entry
    was born in weekly files, and in the old form of its line, numbers_in goes by the
    key."""
    add: re.Pattern[bytes] = re.compile(
        b'"ev": "add", "id": "(?:%b)"' % ("|".join(numbers) or "[^\"]+").encode("ascii")
    )
    adds: bytes = b"\n".join(
        x for x in raw.split(b"\n") if b'"ids": {' in x and add.search(x)
    )
    size: int = ledger.constants.ON_HEX
    return {
        core.change.line_key(ev)[:size]: uid[:size]
        for _, ev in jsonl.line.numbered_lines(adds)
        if (uid := core.change.line_ids(ev).get(str(ev["id"])))
    }
