"""The numbers of entries that a change names, read under other numbers."""

from __future__ import annotations

import re
from collections.abc import Mapping

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

# the start of an answer: the decision it is about, and what is right now; only the ids
# in it name entries, those in the sentence behind it are text
HEAD_RE: re.Pattern[str] = re.compile(
    r"D-[1-9][0-9]* (?:still right|not needed|changed by [A-Z]{1,3}-[1-9][0-9]*)"
    r"(?= \((?:user|lead)\): )"
)


def head(answer: str) -> str:
    """The start of one stored answer that names entries, "" for another text."""
    m: re.Match[str] | None = HEAD_RE.match(answer)
    return m[0] if m else ""

# the fields, beside `links`, whose ids move with an entry that gets another number, as
# do the records at the end of each sentence of `result` (`records_match`) and the start
# of each answer to a "check again" mark (`core.numbers.head`)
ID_FIELDS: tuple[str, ...] = ("stage", "supersedes", "superseded_by", "follows")
ID_LISTS: tuple[str, ...] = (  # several ids as text, "T-5, DB-3" (`ids_of`)
    "then", "fixes", "why_from", "turns", "signed_off", "rests_on",
    ledger.constants.DROPPED,
)


# ---- the ids in one line ------------------------------------------------------------
def named_ids(ev: core.change.Event) -> list[str]:
    """The ids a line names as entries: its own, `links`, ID_FIELDS, ID_LISTS, the
    records of a `result` and the start of an answer (a note or another text that holds
    an id does not count)."""
    f: object = ev.get("f")
    if not isinstance(f, dict):
        return []
    links: object = f.get("links")
    found: list[object] = [
        ev.get("id"),
        *(links if isinstance(links, list) else []),
        *(i for k in ID_LISTS for i in core.entry.ids_of(f.get(k))),
        *(f.get(k) for k in ID_FIELDS),
        *(
            i
            for x in str(f.get("result", "")).splitlines()
            if (m := core.entry.records_match(x))
            for i in ledger.constants.ANY_ID_RE.findall(m[2])
        ),
        *(
            i
            for x in str(f.get(ledger.constants.ANSWERS, "")).splitlines()
            for i in ledger.constants.ANY_ID_RE.findall(head(x))
        ),
    ]
    return list(dict.fromkeys(
        x for x in found if isinstance(x, str) and ledger.constants.ID_RE.match(x)
    ))


def on_field(ev: Mapping[str, object]) -> dict[str, str]:
    """`on` of a line; {} for one of an older kit."""
    on: object = ev.get("on")
    return {k: str(v) for k, v in on.items()} if isinstance(on, dict) else {}


def reread(ev: core.change.Event, now: dict[str, str]) -> core.change.Event:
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
        if ids := core.entry.ids_of(f.get(k)):
            out[k] = ", ".join(now.get(i, i) for i in ids)
    if f.get("result"):
        said: list[str] = str(f["result"]).splitlines()
        out["result"] = "\n".join(_reread_records(x, now) for x in said)
    if f.get(ledger.constants.ANSWERS):
        said = str(f[ledger.constants.ANSWERS]).splitlines()
        out[ledger.constants.ANSWERS] = "\n".join(_reread_answer(x, now) for x in said)
    return {**ev, "id": new(ev["id"]), "f": out}


def _reread_answer(answer: str, now: dict[str, str]) -> str:
    """One answer to a "check again" mark with other numbers in its start; the sentence
    behind it is text and stays."""
    start: str = head(answer)
    return ledger.constants.ANY_ID_RE.sub(
        lambda i: now.get(i[0], i[0]), start
    ) + answer[len(start):]


def _reread_records(sentence: str, now: dict[str, str]) -> str:
    """One line of a `result` with other numbers in its records; the words before them
    are text and stay."""
    m: re.Match[str] | None = core.entry.records_match(sentence)
    if m is None:
        return sentence
    ids: str = ledger.constants.ANY_ID_RE.sub(lambda i: now.get(i[0], i[0]), m[2])
    return sentence[:m.start(2)] + ids + sentence[m.end(2):]


# ---- what the user reads of it ------------------------------------------------------
def moved_line(numbers: list[str], title: object, now: str) -> str:
    """What the user reads of an entry that had `numbers` and has the number `now`."""
    more: str = f" (for a time {', '.join(numbers[1:])})" if numbers[1:] else ""
    name: str = " ".join(str(title).split())
    return f'two entries were {numbers[0]}: "{name}" (added later) is now {now}{more}'


def under(ev: core.change.Event, new: dict[str, str]) -> core.change.Event:
    """`ev` with other numbers (old -> new) wherever it names entries, also in what it
    adds and takes away."""
    if all(x == y for x, y in new.items()):
        return ev
    out: core.change.Event = reread(ev, new)
    for change in ("more", "less"):
        if isinstance(ev.get(change), dict):
            out[change] = reread({**ev, "f": ev[change]}, new)["f"]
    return out
