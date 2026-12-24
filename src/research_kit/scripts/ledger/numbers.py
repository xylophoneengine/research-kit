"""One number that two computers gave to two entries.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from research_kit.scripts import ledger

# the fields, beside `links`, whose ids move with an entry that gets another number, as
# do the records at the end of each sentence of `result` (`_records`)
ID_FIELDS: tuple[str, ...] = ("stage", "supersedes", "superseded_by", "follows")
ID_LISTS: tuple[str, ...] = (  # several ids as text, "T-5, DB-3" (`_ids_of`)
    "then", "why_from", "turns", "signed_off"
)


# ---- one number for two entries (T-501, D-642) ------------------------------
# Two computers log T-12 before a sync, and git keeps the lines of both. The later
# entry gets the next free number through a renumber line; no line is changed. An
# entry is known by the line_key of its add, whatever its number: every line says
# with `on` which entries it means, so it follows them wherever it stands.


def _named(ev: dict[str, object]) -> list[str]:
    """The ids a line names as entries: its own, `links`, ID_FIELDS, ID_LISTS and the
    records of a `result` (a note or another text that holds an id does not count)."""
    f: object = ev.get("f")
    if not isinstance(f, dict):
        return []
    links: object = f.get("links")
    found: list[object] = [
        ev.get("id"),
        *(links if isinstance(links, list) else []),
        *(i for k in ID_LISTS for i in ledger.model._ids_of(f.get(k))),
        *(f.get(k) for k in ID_FIELDS),
        *(
            i
            for x in str(f.get("result", "")).splitlines()
            if (m := ledger.model._records(x))
            for i in ledger.constants.ANY_ID_RE.findall(m[2])
        ),
    ]
    return list(dict.fromkeys(
        x for x in found if isinstance(x, str) and ledger.constants.ID_RE.match(x)
    ))


def _on(ev: dict[str, object]) -> dict[str, str]:
    """`on` of a line; {} for one of an older kit."""
    on: object = ev.get("on")
    return {k: str(v) for k, v in on.items()} if isinstance(on, dict) else {}


def _reread(ev: dict[str, object], now: dict[str, str]) -> dict[str, object]:
    """`ev` with other numbers (old -> new) wherever it names entries (`_named`)."""

    def new(x: object) -> object:
        return now.get(x, x) if isinstance(x, str) else x

    f: object = ev["f"]
    assert isinstance(f, dict)
    out: dict[str, object] = {k: new(v) if k in ID_FIELDS else v for k, v in f.items()}
    if isinstance(f.get("links"), list):
        out["links"] = [new(x) for x in f["links"]]
    for k in ID_LISTS:
        if ledger.model._ids_of(f.get(k)):
            out[k] = ", ".join(now.get(i, i) for i in ledger.model._ids_of(f[k]))
    if f.get("result"):
        said: list[str] = str(f["result"]).splitlines()
        for n, x in enumerate(said):
            if m := ledger.model._records(x):  # the words before them are text and stay
                ids: str = ledger.constants.ANY_ID_RE.sub(
                    lambda i: now.get(i[0], i[0]), m[2]
                )
                said[n] = x[:m.start(2)] + ids + x[m.end(2):]
        out["result"] = "\n".join(said)
    return {**ev, "id": new(ev["id"]), "f": out}


def _move(n: int, ev: dict[str, object]) -> tuple[str, str, list[str]]:
    """(old number, new number, line keys) of a renumber line. The first key is that
    of the moved entry's add, the others those of lines without `on` that mean it."""
    old: object = ev.get("id")
    f: object = ev.get("f")
    to, lines = (f.get("to"), f.get("lines")) if isinstance(f, dict) else (None, None)
    if not (
        isinstance(old, str)
        and ledger.constants.ID_RE.match(old)
        and isinstance(to, str)
        and ledger.constants.ID_RE.match(to)
        and ledger.model._num(to) > ledger.model._num(old)
        and isinstance(lines, list)
        and lines
        and all(isinstance(x, str) for x in lines)
    ):
        raise ledger.model._bad(
            n, 'a renumber line needs an id, a higher id in "to" and line keys in '
            '"lines"', ledger.model._hint_for(ev.get("kit"))
        )
    return old, to, lines


# (line number, line, an id in it, the entry rk takes it for, the others it may mean)
Guess = tuple[int, dict[str, object], str, str, list[str]]


def _renumbered(
    rows: list[tuple[int, dict[str, object]]], guessed: list[Guess] | None = None
) -> list[tuple[int, dict[str, object]]]:
    """`rows` as the renumber lines among them say, wherever they stand: each line
    under the number its entries have now; a renumber line itself becomes a change of
    the moved entry, f {"was": "T-12 until <time>"} (`numbers_before` reads it). Of two
    renumber lines that move one entry from the same number (both computers repaired),
    the earlier one counts. `guessed` gets the lines that do not say (`on`) which entry
    they mean, when their session is not that of the entry they count for alone."""
    moves: list[tuple[int, dict[str, object]]] = sorted(
        (x for x in rows if x[1].get("ev") == "renumber"),
        key=lambda x: ledger.model._when(x[1]),
    )
    if not moves:
        return rows
    step: dict[tuple[str, str], str] = {}  # (entry, a number it had) -> the next one
    means: dict[tuple[str, str], str] = {}  # (line without `on`, id in it) -> entry
    had: dict[str, set[str]] = {}  # entry -> every number it had on some computer
    for n, ev in moves:
        old, to, lines = _move(n, ev)
        entry: str = lines[0][:ledger.constants.ON_HEX]
        step.setdefault((entry, old), to)
        for key in lines:
            means.setdefault((key, old), entry)
        had.setdefault(entry, set()).update((old, to))
    now: dict[str, str] = {}  # entry -> its number
    for entry, numbers in had.items():
        to = min(
            numbers, key=ledger.model._num
        )  # the one of its add: a number only goes up
        while (entry, to) in step:
            to = step[entry, to]
        now[entry] = to
    left: set[str] = {old for _, old in step}  # numbers an entry moved away from
    stay: dict[str, tuple[str, object]] = {  # entries added under one, moved or not
        ledger.model.line_key(ev)[: ledger.constants.ON_HEX]: (
            str(ev["id"]),
            ev.get("sid"),
        )
        for _, ev in rows
        if ev.get("ev") == "add" and str(ev.get("id")) in left
    }
    out: list[tuple[int, dict[str, object]]] = []
    for n, ev in rows:
        if ev.get("ev") == "renumber":
            entry = _move(n, ev)[2][0][:ledger.constants.ON_HEX]
            was: str = ", ".join(
                sorted(had[entry] - {now[entry]}, key=ledger.model._num)
            )
            out.append((n, {
                **ev, "id": now[entry], "on": {now[entry]: entry},
                "f": {"was": f"{was} until {ev.get('ts')}"},
            }))  # fmt: skip
            continue
        on: dict[str, str] = _on(ev)
        new: dict[str, str] = {}
        for x in _named(ev):
            entry = on.get(x, "")
            if x in left and entry not in now and entry not in stay:
                entry = means.get((ledger.model.line_key(ev), x), "")
                if guessed is not None and (ev["ev"], ev["id"]) != ("add", x):
                    here: str = now.get(entry, x)
                    may: dict[str, object] = {  # entry (number of now) -> its session
                        now.get(k, x): sid for k, (i, sid) in stay.items() if i == x
                    }
                    others: list[str] = [i for i in may if i != here]
                    sid: object = ev.get("sid") or None
                    sure: bool = bool(sid) and may.get(here) == sid
                    if others and not (sure and sid not in map(may.get, others)):
                        guessed.append((n, ev, x, here, others))
            if entry in now:
                new[x] = now[entry]
        out.append((n, _reread(ev, new) if new else ev))
    return out


def holders_of(state: dict[str, ledger.model.Entry], number: str) -> list[str]:
    """The entries that have or had `number`, as their numbers of now, the one that has
    it first."""
    return [
        *([number] if number in state else []),
        *(e.id for e in state.values()
          if "was" in e.extra and number in ledger.model.numbers_before(e)),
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
    rows: list[tuple[int, dict[str, object]]] = [
        x
        for x in ledger.model._rows(
            b"\n".join(x for x in raw.split(b"\n") if some.search(x))
        )
        if x[1].get("ev") in ("add", "renumber")
    ]
    at: dict[str, str] = {
        ledger.model.line_key(old)[:ledger.constants.ON_HEX]: str(new["id"])
        for (_, old), (_, new) in zip(rows, _renumbered(rows)) if old["ev"] == "add"
    }
    moves: list[tuple[str, str, list[str]]] = [
        _move(n, ev) for n, ev in rows if ev["ev"] == "renumber"
    ]
    return at, {(lines[0][:ledger.constants.ON_HEX], old) for old, _, lines in moves}


def _repair_lines(
    rows: list[tuple[int, dict[str, object]]], who: str
) -> tuple[list[dict[str, object]], list[str]]:
    """The renumber lines that leave each entry of the ledger `rows` a number of its
    own, with a receipt for each. The earlier entry keeps the number. A line without
    `on`, or with one that is the key of no add, goes with the one entry its session
    logged, else with the last one before it (`_guess_lines` tells those)."""
    now: list[tuple[int, dict[str, object]]] = _renumbered(rows)
    adds: dict[str, list[int]] = {}  # number -> the places of its adds in `rows`
    used: set[str] = set()
    for i, ((_, raw), (_, ev)) in enumerate(zip(rows, now)):
        used.add(str(raw.get("id")))
        if raw.get("ev") == "renumber":
            used.add(_move(rows[i][0], raw)[1])
        elif raw.get("ev") == "add":
            adds.setdefault(str(ev.get("id")), []).append(i)
    out: list[dict[str, object]] = []
    said: list[str] = []
    for old, at in adds.items():
        if len(at) < 2:
            continue
        lines: dict[int, list[str]] = {
            i: [ledger.model.line_key(rows[i][1])] for i in at
        }
        here: list[int] = [i for i in at if rows[i][1].get("id") == old]
        entries: set[str] = {
            keys[0][: ledger.constants.ON_HEX] for keys in lines.values()
        }
        for j, (_, raw) in enumerate(rows):
            if (
                not here or j in at or raw.get("ev") == "renumber"
                or old not in _named(raw) or old not in _named(now[j][1])
                or _on(raw).get(old) in entries  # it says so itself
            ):
                continue
            mine: list[int] = [
                i for i in here if raw.get("sid") and
                rows[i][1].get("sid") == raw["sid"]
            ]
            i = mine[0] if len(mine) == 1 else max(
                (i for i in here if i < j), default=here[0]
            )
            lines[i].append(ledger.model.line_key(raw))
        first, *later = sorted(at, key=lambda i: ledger.model._when(rows[i][1]))
        seen: set[str] = {lines[first][0]}
        for i in later:
            if lines[i][0] in seen:
                continue
            seen.add(lines[i][0])
            to: str = ledger.model.next_id(used, old.split("-")[0])
            used.add(to)
            f: object = rows[i][1].get("f")
            title: object = f.get("title") if isinstance(f, dict) else ""
            out.append(
                ledger.model.make_event(
                    who, "renumber", old, {"to": to, "lines": lines[i]}
                )
            )
            said.append(_moved_line([old], title, to))
    return out, said


def _moved_line(numbers: list[str], title: object, now: str) -> str:
    """What the user reads of an entry that had `numbers` and has the number `now`."""
    more: str = f" (for a time {', '.join(numbers[1:])})" if numbers[1:] else ""
    name: str = " ".join(str(title).split())
    return f'two entries were {numbers[0]}: "{name}" (added later) is now {now}{more}'


def _guess_lines(
    state: dict[str, ledger.model.Entry], guessed: list[Guess]
) -> dict[str, list[str]]:
    """What the user reads of `guessed` lines (`_renumbered`) -> the keys of the lines:
    which entry they count for, which they may mean, and what puts it right."""

    def name(eid: str) -> str:
        title: str = " ".join(state[eid].title.split()) if eid in state else "?"
        return f'{eid} "{title[:60]}"'

    out: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for n, ev, number, here, others in guessed:
        f: object = ev.get("f")
        status: str = str(f.get("status")) if isinstance(f, dict) else ""
        verb: str = {"done": "close", "dropped": "drop", "shelved": "shelve"}.get(
            status, ""
        )
        do: str = "rk set {to} says it there (rk show {here}: what the {line} changed)"
        if ev.get("id") != number:
            do = f"rk set {ev.get('id')} --link {{to}}"
        elif verb:
            do = f"rk reopen {{here}} --note TEXT and rk {verb} {{to}} --note TEXT"
        meant: str = f"for {name(here)}: if {' or '.join(map(name, others))} was meant"
        do = do.replace("{to}", "|".join(others)).replace("{here}", here)
        at, keys = out.setdefault((number, meant, do), ([], []))
        at.append(str(n))
        keys.append(f"{ledger.model.line_key(ev)} {number}")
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
