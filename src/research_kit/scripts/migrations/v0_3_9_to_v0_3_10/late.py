"""Lines of the old form that come after the move are fitted in."""

from __future__ import annotations

import collections
import contextlib
import json
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, persistence
from research_kit.scripts.ledger.persistence import importing, jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

MISFITS_MAX: int = 20  # that a file may have: each takes a reading of the whole ledger


# ---- joining a second file ----------------------------------------------------------
def stripped(raw: bytes) -> list[bytes]:
    """The lines of the file `raw`, each at its place, without a BOM and line ends."""
    return [x.strip() for x in raw.removeprefix(jsonl.weekly.BOM).split(b"\n")]


class Anew(NamedTuple):
    """How a line of the old form is read whose `on` holds the key that an add had
    before somebody edited it by hand."""

    line: bytes  # with the key that the add has now, only for reading
    counts_for: dict[str, str]  # number in the line -> title of that add


def fitted(
    text: list[bytes], own: dict[bytes, core.change.Event], made: set[str],
    anew: dict[bytes, Anew], whole: bool,
) -> tuple[list[bytes], dict[bytes, str]]:
    """(the lines `own` of the old form, with their ids, read behind `text`, the lines
    from before the move; those that do not fit there -> why). A number that two entries
    have then is left to `persistence.repair`. `made`: what other lines make, those of
    `text` too (`_made`); `whole` as in `take_in`."""
    bad: dict[bytes, str] = {}
    own = own | {x: json.loads(anew[x].line) for x in own if x in anew}
    for _ in range(MISFITS_MAX):
        # again after each: the lines of an entry wait with its add
        while more := _without_entry(
            {x: ev for x, ev in own.items() if x not in bad}, made, whole
        ):
            bad.update(more)
        plain: dict[bytes, bytes] = {
            anew[x].line if x in anew else jsonl.line.without_ids(x): x
            for x in own if x not in bad
        }
        if not plain:
            return [], bad
        both: bytes = v0_3_9_to_v0_3_10.old_ledger.joined(b"\n".join(text), [*plain])
        try:
            both = v0_3_9_to_v0_3_10.old_ledger.repaired(both)[0]
        except ledger.errors.LedgerError as err:
            line, why = _blamed(both, str(err))
            if line not in plain:
                raise
            bad[plain[line]] = why
            continue
        return [
            _as_written(plain[x], line)
            for x, line in v0_3_9_to_v0_3_10.old_ledger.all_with_ids(both).items()
            if x in plain
        ], bad
    raise ledger.errors.LedgerError(
        f"{MISFITS_MAX} of its lines or more do not fit, one of them: "
        f"{[*bad.values()][-1]}"
    )


def named_anew(
    found: dict[bytes, core.change.Event], made: set[str], whole: bool
) -> dict[bytes, Anew]:
    """The lines of the file `found` that call an entry by a key which nobody has, no
    line of the file nor the ledger (`made`), and that count for the add with the
    number (`_edited_add`), as they do for an rk 0.3.9."""
    try:
        read: list[tuple[int, core.change.Event, dict[str, str]]] = [
            *v0_3_9_to_v0_3_10.old_ledger.meant([*enumerate(found.values())])
        ]
    except ledger.errors.LedgerError:  # a broken renumber line: `_blamed` names it
        return {}
    known: set[str] = made | numbers_made(found.values())
    for _, ev, _ in read:
        if ev["ev"] == "renumber":
            known.update(_means(ev).values())
    adds: dict[str, list[core.change.Event]] = {}  # by the number of now
    first: dict[str, float] = {}  # key -> the time of the first line that has it
    for _, ev, now in read:
        if ev["ev"] == "add":
            adds.setdefault(now[str(ev["id"])], []).append(ev)
        for key in _means(ev).values():
            first[key] = min(_at(ev), first.get(key, _at(ev)))
    out: dict[bytes, Anew] = {}
    for line, (_, ev, now) in zip(found, read):
        on: dict[str, str] = core.numbers.on_field(ev)
        meant: dict[str, core.change.Event] = {
            x: add for x, key in on.items() if key not in known
            and (add := _edited_add(adds.get(now.get(x, ""), []), ev, first, whole))
        }
        if meant:
            plain: core.change.Event = json.loads(jsonl.line.without_ids(line))
            keys: dict[str, str] = {
                x: core.change.entry_key(add) for x, add in meant.items()
            }
            out[line] = Anew(
                json.dumps({**plain, "on": {**on, **keys}}).encode("ascii"),
                {
                    x: str(jsonl.alike.fields(add).get("title"))
                    for x, add in meant.items()
                },
            )
    return out


def _edited_add(
    adds: list[core.change.Event], ev: core.change.Event, first: dict[str, float],
    whole: bool,
) -> core.change.Event | None:
    """The one of `adds`, those with one number, that the line `ev` means by a key from
    before an edit. None when there are two, and when `ev` seems to mean an entry whose
    add is missing: it is older than the add, or the add had its text of now before
    `ev` was written, since an older line has that key (`first`: key -> time). A clock
    that is behind looks the same, so a `whole` file, whose lines cannot wait for
    another, is read as an rk 0.3.9 reads it."""
    if len(adds) != 1:
        return None
    if whole:
        return adds[0]
    since: float = first.get(core.change.entry_key(adds[0]), _at(ev))
    return adds[0] if _at(adds[0]) <= _at(ev) <= since else None


def _at(ev: core.change.Event) -> float:
    """The time of a line in seconds."""
    return core.change.time_of(ev) or 0.0


def said_anew(anew: dict[bytes, Anew]) -> list[str]:
    """What the user reads of the lines `anew`, one sentence for each entry."""
    count: collections.Counter[tuple[str, str]] = collections.Counter(
        x for read in anew.values() for x in read.counts_for.items()
    )
    return [
        f"{n} line{'s name' if n > 1 else ' names'} {eid} by an older text of it: "
        f'counted for {eid} "{" ".join(title.split())}"'
        for (eid, title), n in count.items()
    ]


def _as_written(line: bytes, read: bytes) -> bytes:
    """The old `line`, letter for letter, with the ids of `read`, the same line, maybe
    under another `on` (`named_anew`). One that has ids of its own keeps those."""
    plain: bytes = jsonl.line.without_ids(line)
    if "ids" in json.loads(plain):
        return plain
    return v0_3_9_to_v0_3_10.old_ledger.with_ids(
        plain, core.change.line_ids(json.loads(read))
    )


def numbers_made(events: Iterable[core.change.Event]) -> set[str]:
    """The numbers that the lines `events` give, and the names of the entries that they
    add, as `on` of other lines has them: by the add's text, and by its fixed id."""
    out: set[str] = set()
    for ev in events:
        eid: str = str(ev["id"])
        if ev["ev"] == "add":
            keys: tuple[str, ...] = (
                core.change.line_key(ev), core.change.line_ids(ev).get(eid, "")
            )
            out.update((eid, *(k[:ledger.constants.ON_HEX] for k in keys)))
        elif ev["ev"] == "renumber":
            out.add(str(jsonl.alike.fields(ev).get("to")))
    return out


def _without_entry(
    own: dict[bytes, core.change.Event], made: set[str], whole: bool
) -> dict[bytes, str]:
    """Those of `own` that name an entry which neither they nor the lines behind `made`
    (`_made`) add -> the word on it. The number alone does not tell: it may be that of
    another entry here. Out of a `whole` file a line comes as it is when the number is
    nobody's here: the entry it links to was cut out by hand and will not come."""
    there: set[str] = made | numbers_made(own.values())
    out: dict[bytes, str] = {}
    for line, ev in own.items():
        lost: list[str] = [
            i for i, x in _means(ev).items()
            if x not in there and (i in made or not whole)
        ]
        if ev["ev"] not in ("add", "renumber") and ev["id"] not in there:
            out[line] = f"there is no entry {ev['id']}"
        elif lost:
            out[line] = f"the entry that it calls {lost[0]} is not there"
    return out


def _means(ev: core.change.Event) -> dict[str, str]:
    """Each number in a line of the old form -> the entry that it means, as far as the
    line says so."""
    keys: object = jsonl.alike.fields(ev).get("lines")
    if ev["ev"] == "renumber" and isinstance(keys, list) and keys:
        return {str(ev["id"]): str(keys[0])[:ledger.constants.ON_HEX]}
    return core.numbers.on_field(ev)


def _blamed(raw: bytes, err: str) -> tuple[bytes, str]:
    """(the line of the ledger `raw` that the error `err` names by its number, what it
    says of it); b"" when it names none."""
    m: re.Match[str] | None = re.match(
        rf"{re.escape(ledger.constants.LEDGER_REL)}(?: line |:)(\d+):? (.*)", err, re.S
    )
    if m is None:
        return b"", ""
    why: str = m[2].removesuffix(f"; {ledger.errors.fix_hint()}")
    return raw.split(b"\n")[int(m[1]) - 1].strip(), why


def set_apart(repo: Path, project: str) -> Path:
    """Gives pm/ledger.jsonl a second name beside it, then puts the marker in the place
    of the first; the new path. So there is a pm/ledger.jsonl at every moment, and
    whatever stops the steps, the next command finds the file and takes in its lines
    (`persistence.importing.copies.join_copies`)."""
    with jsonl.lock.open_ledger(repo) as fh, jsonl.lock.let_go(fh):
        return apart(repo, project)


def apart(repo: Path, project: str) -> Path:
    """The steps of `set_apart`, for who has the ledger's lock."""
    side: Path = persistence.begin.marker_beside(repo, project)
    beside: Path = _second_name(repo)
    persistence.begin.put_file(repo, side)
    return beside


def _second_name(repo: Path) -> Path:
    """Gives pm/ledger.jsonl a second name, one that no other file has. Under the lock:
    a name picked before it may be the one that another command has just used."""
    while True:
        beside: Path = v0_3_9_to_v0_3_10.side.free(repo / "pm", "ledger-", ".jsonl")
        # taken meanwhile, as on Windows, where the lock is gone by now: the next name
        with contextlib.suppress(FileExistsError):
            try:
                os.link(repo / jsonl.weekly.FILE, beside)
            except FileExistsError:
                raise
            except OSError:
                # a disk without hard links (FAT, some network drives). No copy: a line
                # written meanwhile on Windows would be lost. Nor os.replace, which goes
                # over another file there; os.rename does not
                os.rename(repo / jsonl.weekly.FILE, beside)
            return beside


def join_apart(repo: Path, project: str) -> list[str]:
    """The marker in the place of the old ledger, whose lines that the weekly files lack
    are taken over."""
    return join_beside(repo, set_apart(repo, project))


def join_beside(repo: Path, beside: Path) -> list[str]:
    """Takes over the lines of the old ledger, now `beside`, that the weekly files lack;
    a receipt."""
    receipt, why = importing.copies.join_weekly(repo, beside)
    if why:
        raise ledger.errors.LedgerError(
            "the weekly files count now, but not all lines of the old "
            f"{jsonl.weekly.FILE} could be "
            f"taken over: {why}. It is {v0_3_9_to_v0_3_10.side.rel(repo, beside)}, and "
            "rk tries it again "
            "before each command"
        )
    return [
        receipt
        or f"the old {jsonl.weekly.FILE} had no line that the weekly files lack; it is "
        "in "
        f"{jsonl.weekly.COPIES_REL}/ now"
    ]


# ---- rk migrate --from ---------------------------------------------------------------
def from_file(repo: Path, file: Path) -> list[str]:
    """`rk migrate --from FILE`: what FILE (a backup, a copy that was put aside, an old
    ledger) has more than the weekly files, also when only the marker is there."""
    data: bytes = file.read_bytes()
    jsonl.weekly.form_of(repo)  # refuses a newer one
    mark: jsonl.weekly.Marker | None = jsonl.weekly.marker_of(
        (repo / jsonl.weekly.FILE).read_bytes()
    )
    if mark is None:
        jsonl.weekly.weekly(repo)  # refuses it with the way out
    assert mark is not None
    lost: bool = not jsonl.weekly.week_files(repo)
    if not jsonl.weekly.is_ours(repo, mark.project, data) and (
        v0_3_9_to_v0_3_10.old_ledger.guessed_project(data) != mark.project
    ):
        raise ledger.errors.LedgerError(
            f"{file} is of another project; nothing was written"
        )
    with jsonl.lock.open_ledger(repo) as fh:
        try:
            taken: importing.lines.Taken = importing.lines.take_in(
                repo, mark.project, data, whole=True
            )
        finally:
            jsonl.lock.unlock(fh)
    if taken.new:
        importing.copies.show_new(repo)
    said: list[str] = [f"{file}: {importing.copies.told_of(taken)}"]
    if lost and taken.new:
        said.append(_what_is_lost(repo, file))
    return said


def _what_is_lost(repo: Path, file: Path) -> str:
    """The word on a ledger that is back as it was on the day of a backup."""
    top: dict[str, int] = {}
    for eid in persistence.reading.load(repo):
        prefix: str = eid.partition("-")[0]
        top[prefix] = max(top.get(prefix, 0), core.change.num(eid))
    last: str = ", ".join(f"{p}-{n}" for p, n in sorted(top.items()))
    return (
        f"this is the ledger of {jsonl.weekly.day_of(file)}: entries made since then "
        "are missing. "
        f"The highest numbers in it are {last}; those after them will be given again"
    )
