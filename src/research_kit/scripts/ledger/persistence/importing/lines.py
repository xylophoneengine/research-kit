"""Lines of another file that are new here are taken into the ledger."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, persistence
from research_kit.scripts.ledger.persistence import jsonl, sqlite
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10


# ---- weekly files: the lines of any other file --------------------------------------
class Taken(NamedTuple):
    """What the weekly files made of the lines of another file."""

    new: list[bytes]  # those that they lacked, as they were written
    edited: list[str]  # what the user reads of those that have another text here
    unread: int  # those that rk cannot read
    misfits: list[str]  # why others do not fit, each with its place in that file
    anew: list[str]  # what the user reads of those in `new` that are `Anew`


class Replaced(ledger.errors.LedgerError):
    """After the write lines of the other file are in no weekly file, or rk cannot
    tell. `told`: what the user reads of those that were written, "" for none."""

    def __init__(self, new: list[bytes], how: str, rest: str, anew: list[str]) -> None:
        """Says what came in, `how`, and the `rest`; the other file is still where it
        was. `anew` as in `Taken`."""
        n: int = len(new)
        named: str = f" ({jsonl.written.ids_in(new)})" * bool(n)
        said: str = "; ".join([f"{n} line{'s' * (n != 1)} {how}{named}, {rest}", *anew])
        self.told: str = said if n else ""
        super().__init__(f"{said}: run the command again")


def take_in(repo: Path, project: str, raw: bytes, whole: bool = False) -> Taken:
    """Writes the lines of `raw`, a ledger of either form or a part of one, that the
    weekly files lack into the files of their weeks. Under the ledger's lock. A line
    that somebody edited by hand, here or there, is not taken in: the text here counts.
    Nor is one of the old form that does not fit; the others do not wait for it.
    `whole`: no second part of `raw` will come, so a line that waits is one that is
    lost (`_edited_add`, `_without_entry`)."""
    lines: list[bytes] = jsonl.weekly.lines_in(raw)
    found: dict[bytes, core.change.Event] = jsonl.alike.readable(lines)
    # one of the old form: only all lines tell
    old: bool = any(
        "sum" not in ev and jsonl.line.without_ids(x) == x for x, ev in found.items()
    )
    text: list[bytes] = []
    # before the lines here are read: it may repair a number, by a new line
    if old and jsonl.weekly.week_names(repo):
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            text = [  # those from before the move, as they were; only what counts
                y for _, x in sqlite.lines.counted(con, repo)
                if (y := jsonl.line.without_ids(x)) != x
            ]
    names: list[str] = jsonl.weekly.week_names(repo) if old else sorted({
        jsonl.weekly.week_of(ev) for ev in found.values()
    })
    own, ours, twins = _compared(found, jsonl.weekly.lines_here(repo, names))
    new: list[bytes] = [x for x in own if x not in twins]
    bad: dict[bytes, str] = {}
    anew: dict[bytes, v0_3_9_to_v0_3_10.late.Anew] = {}
    if any(not core.change.line_ids(own[x]) for x in new):
        rest: dict[bytes, core.change.Event] = {
            x: own[x] for x in new if not core.change.line_ids(own[x])
        }
        straight: list[bytes] = [x for x in new if x not in rest]
        # an add with another text there makes the entry that the lines there mean
        made: set[str] = v0_3_9_to_v0_3_10.late.numbers_made([
            *ours.values(), *(ev for x, ev in found.items() if x not in rest),
        ])
        if len(found) == len(lines):  # a broken one may be the add that is missing
            anew = v0_3_9_to_v0_3_10.late.named_anew(found, made, whole)
        new, bad = v0_3_9_to_v0_3_10.late.fitted(text, rest, made, anew, whole)
        new = [*straight, *new]
        anew = {x: read for x, read in anew.items() if x in rest and x not in bad}
    # some may have come since the look at the files
    jsonl.append.write_lines(repo, jsonl.append.missing(repo, new), project)
    try:
        there: set[bytes] = {  # read again: only then the other file may go
            jsonl.line.without_ids(x)
            for x in jsonl.weekly.lines_here(
                repo, jsonl.weekly.week_names(repo) if old else names
            )
        }
    except (OSError, ledger.errors.LedgerError) as err:
        raise Replaced(
            new, "written", f"but the ledger could not be read again ({err})",
            v0_3_9_to_v0_3_10.late.said_anew(anew),
        ) from None
    out: list[bytes] = [
        x for x in found if x not in twins and x not in bad
        and jsonl.line.without_ids(x) not in there
    ]
    if out:
        raise Replaced(
            [x for x in new if jsonl.line.without_ids(x) in there], "joined",
            f"{len(out)} not ({jsonl.written.ids_in(out)}), as a file in "
            f"{ledger.constants.DIR_REL}/ was replaced meanwhile (by git or a sync "
            "service)",
            v0_3_9_to_v0_3_10.late.said_anew(
                {x: read for x, read in anew.items() if x not in out}
            ),
        )
    said: list[str] = [_both_texts(ev, own[x]) for x, ev in twins.items()]
    at: list[bytes] = v0_3_9_to_v0_3_10.late.stripped(raw) if bad else []
    misfits: list[str] = [f"line {at.index(x) + 1}: {why}" for x, why in bad.items()]
    return Taken(
        new,
        said,
        len(lines) - len(found),
        misfits,
        v0_3_9_to_v0_3_10.late.said_anew(anew),
    )


def _compared(
    found: dict[bytes, core.change.Event], here: Iterable[bytes]
) -> tuple[
    dict[bytes, core.change.Event], dict[bytes, core.change.Event],
    dict[bytes, core.change.Event],
]:
    """(the lines `found` in a file that are not `here`; the lines here, when there are
    such; those of the first that are here with another text -> the line here)."""
    said = jsonl.line.without_ids
    kept: dict[bytes, bytes] = {said(x): x for x in here}
    own: dict[bytes, core.change.Event] = {
        x: ev for x, ev in found.items() if said(x) not in kept
    }
    ours: dict[bytes, core.change.Event] = (
        jsonl.alike.readable([*kept.values()]) if own else {}
    )
    there: set[bytes] = {said(x) for x in found}  # the lines here that the file has
    return own, ours, jsonl.alike.edited_lines(own, [
        ev for x, ev in ours.items()
        if ev["ev"] == "add" or not there & {x, said(x)}
    ])


def _both_texts(here: core.change.Event, there: core.change.Event) -> str:
    """The word on an entry whose line has another text in the other file."""
    a, b = jsonl.alike.fields(here), jsonl.alike.fields(there)
    said: list[str] = [
        f"{k} here {_short(a.get(k))}, there {_short(b.get(k))}"
        for k in {**a, **b} if a.get(k) != b.get(k)
    ]
    return f"{here['id']}: {'; '.join(said) or 'not in its fields'}"


def _short(val: object) -> str:
    """A value for a message, on one line and not too long."""
    text: str = json.dumps(val, ensure_ascii=False)
    return text if len(text) <= 80 else f"{text[:77]}..."
