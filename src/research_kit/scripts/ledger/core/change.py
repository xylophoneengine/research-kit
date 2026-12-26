"""What a change is: who changed which entry, when, and what it says now."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime

from research_kit.scripts import ledger

# the `ev` values fold knows
EVENTS: tuple[str, ...] = ("add", "set", "claim", "renumber")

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


def _key(item: object) -> str:
    """What makes an item of a list the same one: the path of a file, else itself."""
    return str(item.get("path")) if isinstance(item, dict) else str(item)


def without(before: object, gone: object) -> object:
    """The list `before` minus the items `gone`; anything else stays as it is."""
    if not isinstance(before, list) or not isinstance(gone, list):
        return before
    drop: set[str] = {_key(x) for x in gone}
    return [x for x in before if _key(x) not in drop]


def joined_value(before: object, new: object) -> object:
    """`before` with `new` added: text at its end, items of a list once each (a file
    replaces the one of its path), so the same link from two computers counts once."""
    if isinstance(new, str):
        return str(before or "") + new
    if not isinstance(new, list):
        return before
    old: list[object] = before if isinstance(before, list) else []
    return list({_key(x): x for x in [*old, *new]}.values())
