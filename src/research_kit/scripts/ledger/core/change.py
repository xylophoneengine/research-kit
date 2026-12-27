"""What a change is: who changed which entry, when, and what it says now."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Iterable
from datetime import datetime

from research_kit.scripts import ledger

# the `ev` values fold knows
EVENTS: tuple[str, ...] = ("add", "set", "claim", "renumber")

COMMIT_HEX: int = 12  # digits of a commit in a line, the same on every computer
HASHED: tuple[str, ...] = ("commits", "changes", "files")  # items known by a commit

Event = dict[str, object]  # what one line of the ledger holds
Line = tuple[int, Event]  # an event and its line number in the file


def newer_kit(events: list[Line], err: ledger.errors.LedgerError) -> None:
    """Raise the clear error when the line `err` names was written by a kit newer
    than this one (its fields may be unknown here); else return."""
    m: re.Match[str] | None = re.match(
        rf"{re.escape(ledger.constants.LEDGER_REL)}:(\d+): ", str(err)
    )
    for n, ev in events:
        if m and n == int(m[1]) and ledger.errors.is_newer(ev.get("kit")):
            raise ledger.errors.LedgerError(
                f"{ledger.constants.LEDGER_REL} line {n} was written by kit "
                f"{ev.get('kit')}, newer than this rk ({ledger.errors.kit_version()}): "
                "update "
                "research-kit, then run rk-sync and rk-doctor"
            ) from None


def line_key(ev: Event) -> str:
    """A ledger line's name, from its content: the same on every computer. Without
    `on`: the adds of one write may name each other."""
    plain: Event = {k: v for k, v in ev.items() if k != "on"}
    text: str = json.dumps(plain, sort_keys=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def entry_key(add: Event) -> str:
    """The name of the entry that the line `add` made, whatever its number is: what
    `on` of other lines holds of the line_key. A line of weekly files says its id; in
    the old form the line_key counts, since an rk 0.3.9 reads that one too."""
    said: dict[str, str] = line_ids(add) if in_week(add) else {}
    key: str = said.get(str(add.get("id"))) or line_key(add)
    return key[:ledger.constants.ON_HEX]


def time_of(ev: Event) -> float | None:
    """The time of a line in seconds; None when it cannot be read or has no zone."""
    try:
        at: datetime = datetime.fromisoformat(str(ev.get("ts")))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


def sort_key(ev: Event) -> tuple[float, str]:
    """Sort key: the earlier line first, in the same order on every computer."""
    return time_of(ev) or 0.0, line_key(ev)


def by_time(events: list[Line]) -> list[Line]:
    """The lines in the order of their times, so that of two changes the later one
    counts wherever a git pull put it (D-655). As they stand in the file: lines of
    the same time; one whose time cannot be read, after all above it. A line that is
    older than the add of its entry (a clock that is behind) comes right after the add,
    also when it stands above it; several of them by their own times."""
    last: float = 0.0
    added: dict[str, tuple[float, int]] = {}  # id -> when it was added, and where
    timed: list[tuple[float, int, Line]] = []
    for place, (n, ev) in enumerate(events):
        own: float | None = time_of(ev)
        at: float = last if own is None else own
        last = max(last, at)
        timed.append((at, place, (n, ev)))
        if ev.get("ev") == "add":
            added.setdefault(str(ev.get("id")), (at, place))

    def order(x: tuple[float, int, Line]) -> tuple[float, int, bool, float, int]:
        """Where a line counts: its time and its place; for one that waits for its add
        those of the add, then its own."""
        at, place, (_, ev) = x
        start, first = added.get(str(ev.get("id")), (0.0, 0))
        if (at, place) >= (start, first):
            return at, place, False, at, place
        # without a time it comes last: so the same order comes out when the lines are
        # sorted once more, now below their add
        own: float | None = time_of(ev)
        return start, first, True, math.inf if own is None else own, place

    return [x for _, _, x in sorted(timed, key=order)]


# ---- small words about an entry -----------------------------------------------------
def num(eid: str) -> int:
    """The number in an id."""
    return int(eid.rsplit("-", 1)[1])


# ---- a line: its ids and its sum ----------------------------------------------------
def old_id(ev: Event) -> str:
    """The id of an old entry, from its add line `ev`: the line_key that line had in the
    old form, so that every computer comes to the same one. `ev` must be the line as it
    stands in the file, before a reader renumbers it or repairs its text."""
    return line_key({k: v for k, v in ev.items() if k not in ("ids", "sum")})


def line_ids(ev: Event) -> dict[str, str]:
    """The id of each number that the line `ev` names; empty for a line without."""
    ids: object = ev.get("ids")
    if not isinstance(ids, dict):
        return {}
    return {str(k): v for k, v in ids.items() if isinstance(v, str)}


def in_week(ev: Event) -> bool:
    """The line `ev` stands in a weekly file. The text of the old form that is made of
    one may keep its `ids`, but never as the last field."""
    return next(reversed(ev), "") in ("ids", "sum")


# ---- what a line says ---------------------------------------------------------------
def unknown_kind(ev: Event) -> str:
    """The kind of line `ev` when this rk does not know it, else ""."""
    kind: str = str(ev.get("ev"))
    return "" if kind in EVENTS else kind


def fields(val: object) -> dict[str, object]:
    """`val` when it is a set of fields, else none: a later rk may write otherwise."""
    return val if isinstance(val, dict) else {}


def as_text(val: object) -> str:
    """A value of a field that this rk does not know, as rk shows it."""
    if isinstance(val, list):
        return ", ".join(map(as_text, val))
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False, separators=(",", ":"))


def same_commit(a: str, b: str) -> bool:
    """Two short forms of one hash: rk writes COMMIT_HEX digits, older lines have as
    many as git showed on that computer."""
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def item_key(item: object, field: str) -> str:
    """What `less` calls an item of `field`, and what makes it the same one: the commit
    and the path of a file, "1a2b3c4d5e6f:src/a.py", else itself. Files read from a
    whole branch have no commit, ":src/a.py"."""
    if field == "files" and isinstance(item, dict):
        return f"{item.get('commit', '')}:{item.get('path', '')}"
    return as_text(item)


def items(val: object) -> list[object]:
    """The items of a field: of a list, or of a text like "T-5, DB-3"."""
    if isinstance(val, list):
        return val
    return [x for x in str(val or "").split(", ") if x]


class Items:
    """The items of one field, each once, in the order in which they came. In the fields
    of commits an item begins with a hash, and the short forms of one are the same."""

    def __init__(self, field: str, found: Iterable[object] = ()) -> None:
        """Begins with the items `found`."""
        self.field: str = field
        self.all: list[object] = []
        # (first digits of the commit, the rest of the key) -> (commit, place in `all`)
        self.at: dict[tuple[str, str], list[tuple[str, int]]] = {}
        for x in found:
            self.put(x)

    def _look(self, item: object) -> tuple[str, list[tuple[str, int]], int]:
        """The commit of `item`, the ones that share the rest of its key, and which of
        them is the same one; -1 for none."""
        commit, rest = "", item_key(item, self.field)
        if self.field in HASHED:
            commit, _, rest = rest.partition(":")
        near: list[tuple[str, int]] = self.at.setdefault((commit[:4], rest), [])
        same: Iterable[int] = (
            n for n, (x, _) in enumerate(near) if x == commit or same_commit(x, commit)
        )
        return commit, near, next(iter(same), -1)

    def __contains__(self, item: object) -> bool:
        """Whether the item is there."""
        return self._look(item)[2] >= 0

    def put(self, item: object) -> None:
        """Adds the item. A file takes the place of the same one; of two short forms of
        a commit the longer one stays."""
        commit, near, n = self._look(item)
        if n < 0:
            near.append((commit, len(self.all)))
            self.all.append(item)
            return
        old, place = near[n]
        long: str = max(old, commit, key=len)
        near[n] = long, place
        if isinstance(item, dict):
            self.all[place] = {**item, "commit": long}
        elif long != old:
            self.all[place] = item


def _like(before: object, now: list[object]) -> object:
    """The items `now` as a list or a text, as `before` was; a text when a field was not
    there, since `Entry` has every list."""
    return now if isinstance(before, list) else as_text(now)


def without(before: object, gone: object, field: str) -> object:
    """The value `before` of `field` minus the items that `gone` names; anything else
    stays as it is."""
    if before is None or not isinstance(gone, list):
        return before
    drop: Items = Items(field, gone)
    return _like(before, [x for x in items(before) if x not in drop])


def joined_value(before: object, new: object, field: str) -> object:
    """The value `before` of `field` with `new` added: a text on a new line, items of a
    list once each (`Items`), so the same link from two computers counts once."""
    if isinstance(new, str):
        return f"{before}\n{new}" if before else new
    if not isinstance(new, list):
        return before
    return _like(before, Items(field, [*items(before), *new]).all)
