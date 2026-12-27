"""Whether two lines say the same, also when one was edited."""

from __future__ import annotations

import json

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.persistence import jsonl


def readable(lines: list[bytes]) -> dict[bytes, core.change.Event]:
    """Those of `lines` that name an entry and a week, with what they say."""
    out: dict[bytes, core.change.Event] = {}
    for line in lines:
        try:
            ev: object = json.loads(line)
        except (ValueError, RecursionError):  # half a line
            continue
        if (
            isinstance(ev, dict)
            and isinstance(ev.get("f"), dict)
            and jsonl.weekly.week_of(ev)
        ):
            if "ev" in ev and ledger.constants.ID_RE.match(str(ev.get("id"))):
                out[line] = ev
    return out


# ---- a line that somebody edited by hand --------------------------------------------
def _places(ev: core.change.Event, both: bool) -> list[tuple[object, ...]]:
    """What a line keeps when somebody edits its text: its entry, its time and its
    session. `both`: also by the number, all that a line without ids says."""
    eid: str = str(ev["id"])
    add: bool = ev["ev"] == "add"
    uid: str = core.change.line_ids(ev).get(eid, "")
    if add and not uid:
        uid = core.change.old_id(ev)
    out: list[tuple[object, ...]] = []
    if uid:  # an entry is added once, whatever the time
        rest: tuple[object, ...] = () if add else (ev["ts"], ev.get("sid"))
        out.append((uid, ev["ev"], *rest))
    if both:
        out.append((eid, ev["ev"], ev["ts"], ev.get("sid")))
    return out


def edited_lines(
    own: dict[bytes, core.change.Event], here: list[core.change.Event]
) -> dict[bytes, core.change.Event]:
    """Those of the lines `own` that are here already with another text -> the line
    here. `here` has the adds, and the changes that the file of `own` lacks: rk writes
    several changes of one entry in one second, so each stands for one line only, that
    with the same fields first, and never for a change that has no field in common."""
    at: dict[tuple[object, ...], list[core.change.Event]] = {}
    for ev in here:
        for place in _places(ev, True):
            at.setdefault(place, []).append(ev)
    out: dict[bytes, core.change.Event] = {}
    used: set[int] = set()
    for same_fields in (True, False):
        for line, ev in own.items():
            twin: core.change.Event | None = next((
                x for place in _places(ev, not core.change.line_ids(ev))
                for x in at.get(place, []) if id(x) not in used
                and _is_alike(x, ev, same_fields)
            ), None)
            if line in out or twin is None:
                continue
            out[line] = twin
            if ev["ev"] != "add":
                used.add(id(twin))
    return out


def _as_written(ev: core.change.Event) -> bool:
    """The sum of the line `ev` fits: nobody edited it."""
    return "sum" in ev and jsonl.line.summed(ev).endswith(f'"{ev["sum"]}"}}'.encode())


def _is_alike(a: core.change.Event, b: core.change.Event, same_fields: bool) -> bool:
    """Whether the line `a` may be `b` with another text: with the same fields, else
    with one of them at least. An entry is added once, whatever the fields; two changes
    that both stand there as rk wrote them are two."""
    if a["ev"] != "add" and _as_written(a) and _as_written(b):
        return False
    one, two = (fields(x).keys() | part_fields(x) for x in (a, b))
    return one == two if same_fields else a["ev"] == "add" or bool(one & two)


def fields(ev: core.change.Event) -> dict[str, object]:
    """The fields of a line."""
    f: object = ev["f"]
    return f if isinstance(f, dict) else {}


def part_fields(ev: core.change.Event) -> set[str]:
    """The fields of which a line says only what is added or taken away."""
    return {
        k for change in ("more", "less")
        if isinstance(val := ev.get(change), dict) for k in val
    }
