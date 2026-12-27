"""The stores beside the ledger (DF-3): pm/viewer-notes.jsonl and pm/inbox.jsonl.

Two append-only JSON Lines files, never the ledger itself (D-194, D-196). rk and the
viewer's routes read and write them here alike: one validation, one lock (D-195). A
store changes only by a whole line appended under a lock on the store file itself
(jsonl/lock.py's lock functions); no such write locks or writes the ledger. The
commands are in operations/entries/notes.py.

Line: {"ts", "who", "ev", "id", "f", "kit"[, "sid"], "harness"[, "on"]}, as a ledger
event (a line by the user has neither sid nor harness).
A `user` line carries no sid. `on` says which entries the ids in f mean, as in a ledger
line (T-501); a reader gets the numbers they have now (`now`).
viewer-notes.jsonl, ids N-<k>: add {text, links}, edit {text, links} (the links
as they were: an edit changes the text only), remove {}.
inbox.jsonl, ids I-<k>: add {type, title, text, links}, take {entry},
dismiss {note, desc} (the viewer's withdraw: note `withdrawn by user`). An item
moves pending -> migrated | dismissed, never back. Links are ledger ids.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import BinaryIO, TypedDict

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import core, persistence, project
from research_kit.scripts.ledger.persistence import jsonl

ITEM_TYPES: tuple[str, ...] = ("debt", "task", "deferred", "fetch")
NOTE_RE: re.Pattern[str] = re.compile(r"^N-([1-9][0-9]*)$")
ITEM_RE: re.Pattern[str] = re.compile(r"^I-([1-9][0-9]*)$")
# store: the form of its ids, and the events it knows with the fields of each
STORES: dict[str, tuple[re.Pattern[str], dict[str, dict[str, type]]]] = {
    constants.NOTES_REL: (NOTE_RE, {
        "add": {"text": str, "links": list},
        "edit": {"text": str, "links": list},
        "remove": {},
    }),
    constants.INBOX_REL: (ITEM_RE, {
        "add": {"type": str, "title": str, "text": str, "links": list},
        "take": {"entry": str},
        "dismiss": {"note": str, "desc": str},
    }),
}


class _Stored(TypedDict, total=False):
    """What a note and an inbox item both have."""

    id: str
    text: str
    links: list[str]
    created: str
    updated: str
    history: list[dict[str, object]]  # ts, who, ev, f of each of its lines
    on: dict[str, str]  # which entries `links` mean (`now` drops it)
    maybe: list[list[str]]  # see `now`


class Note(_Stored, total=False):
    """A NOTE of HTTP-API."""

    author: str
    removed: bool  # `now` drops it


class Item(_Stored, total=False):
    """An inbox ITEM of HTTP-API."""

    type: str  # one of ITEM_TYPES
    title: str
    status: str  # "pending", "migrated" or "dismissed"
    entry: str  # the entry it became, "" for none
    on_entry: dict[str, str]  # as `on`, for `entry`


class Record(Note, Item, total=False):
    """A note or an item as the fold has it, and the `f` of a store line."""

    note: str  # of a dismiss line
    desc: str


class _StoreLine(TypedDict):
    """A line of a store, once `_lines` has checked it."""

    ts: str
    who: str
    ev: str
    id: str
    f: Record


class Payload(TypedDict):
    """The body of GET /api/notes."""

    notes: list[Note]
    inbox: list[Item]


class StoreError(ledger.errors.LedgerError):
    """A server-side fault, not a refused value: a store line that does not parse
    (R8, `<store>:<line>: <what>`), a store that cannot be read or written
    (crit2 m2), or a ledger that does not parse during a link check (crit2 m6)."""


# ---- a line, and the entries it names -----------------------------------------------


def event(
    who: str, ev: str, eid: str, f: dict[str, object],
    on: dict[str, str] | None = None,
) -> core.change.Event:
    """A store line; one by `user` (the viewer) carries no sid and no harness: the
    session that started the viewer did not write it (crit2 m3, blind7 F4)."""
    out: core.change.Event = project.session.make_event(who, ev, eid, f)
    if who == constants.USER:
        out.pop("sid", None)
        out.pop("harness", None)
    return {**out, "on": on} if on else out


def _entries(repo: Path) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """({entry: its number}, {(entry, a number it had before)}), an entry by the start
    of its fixed id; nothing from a ledger that cannot be read. Also by the whole id,
    which comes last: a new note keeps that one, an older note has the start of it."""
    try:
        with contextlib.closing(persistence.reading.open_index(repo)) as con:
            ids: list[tuple[str, str]] = [
                (r["uid"], r["id"]) for r in con.execute("SELECT uid, id FROM entries")
            ]
            old: list[tuple[str, str]] = [
                (r["uid"], r["old"]) for r in con.execute("SELECT * FROM moves")
            ]
    except ledger.errors.LedgerError:
        return {}, set()
    size: int = ledger.constants.ON_HEX
    return (
        {**{uid[:size]: i for uid, i in ids}, **dict(ids)},
        {(uid[:size], i) for uid, i in old},
    )


def on_of(repo: Path, ids: list[str]) -> dict[str, str]:
    """`on` of a line that names `ids`."""
    return {i: k for k, i in _entries(repo)[0].items() if i in ids} if ids else {}


def now(repo: Path, xs: list[Record]) -> list[Record]:
    """The folded `xs` as a reader gets them: links, and the entry an item became, by
    the numbers those entries have now. A line of an older kit has no `on`: where two
    entries had its number, both are linked, and `maybe` holds them, a list for each."""
    named: bool = any(x["links"] or x.get("entry") for x in xs)
    at, moved = _entries(repo) if named else ({}, set())

    def meant(i: str, on: dict[str, str]) -> list[str]:
        """The numbers now of the entry a line calls `i`; several when it may be each
        of them."""
        # a note written beside weekly files has the whole id, which only those know
        for entry in (on.get(i, ""), on.get(i, "")[:ledger.constants.ON_HEX]):
            if entry in at:
                return [at[entry]]
        had: set[str] = {at[k] for k, old in moved if old == i and k in at}
        has: list[str] = [i] if i in at.values() else []
        return [*has, *sorted(had, key=core.change.num)] or [i]

    out: list[Record] = []
    for x in xs:
        new: Record = x.copy()
        new.pop("removed", None)
        new.pop("on", None)
        new.pop("on_entry", None)
        found: list[list[str]] = [meant(i, x["on"]) for i in x["links"]]
        new["links"] = list(dict.fromkeys(i for ids in found for i in ids))
        if x.get("entry"):
            found.append(meant(x["entry"], x["on_entry"]))
            new["entry"] = found[-1][0]
        if maybe := [ids for ids in found if len(ids) > 1]:
            new["maybe"] = maybe
        out.append(new)
    return out


# ---- reading ------------------------------------------------------------------------


def _lines(
    raw: bytes, rel: str, id_re: re.Pattern[str]
) -> list[tuple[int, _StoreLine]]:
    """(line number, event) of each non-blank line; a bad line raises StoreError."""
    out: list[tuple[int, _StoreLine]] = []
    for n, b in enumerate(raw.split(b"\n"), 1):
        if not b.strip():
            continue
        try:
            ev: _StoreLine = json.loads(b.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise StoreError(f"{rel}:{n}: not a JSON line") from None
        if not isinstance(ev, dict):
            raise StoreError(f"{rel}:{n}: not a JSON object")
        if not (
            all(isinstance(ev.get(k), str) for k in ("ts", "who", "ev", "id"))
            and isinstance(ev.get("f"), dict)
        ):
            raise StoreError(f"{rel}:{n}: needs string ts, who, ev, id and an object f")
        if not id_re.match(ev["id"]):
            raise StoreError(f"{rel}:{n}: bad id {ev['id']!r}")
        out.append((n, ev))
    return out


def _shape(f: Mapping[str, object], keys: dict[str, type], where: str) -> None:
    """f has exactly `keys`, each of its type; `links` a list of strings."""
    if set(f) != set(keys) or not all(isinstance(f[k], t) for k, t in keys.items()):
        want: str = ", ".join(f"{k} ({t.__name__})" for k, t in keys.items())
        raise StoreError(f"{where}: f needs exactly {want or 'no field'}")
    links: object = f.get("links")
    if isinstance(links, list) and not all(isinstance(x, str) for x in links):
        raise StoreError(f"{where}: links must be a list of strings")


def _fold(raw: bytes, rel: str) -> dict[str, Record]:
    """Notes (with a `removed` flag) or items by id, in file order. StoreError for a
    line that does not go with those before it."""
    id_re, shapes = STORES[rel]
    out: dict[str, Record] = {}
    for n, ev in _lines(raw, rel, id_re):
        where: str = f"{rel}:{n}"
        kind, eid = ev["ev"], ev["id"]
        x: Record | None = out.get(eid)
        if kind == "add":
            if x is not None:
                raise StoreError(f"{where}: duplicate id {eid}")
            x = out[eid] = Record(id=eid)
        elif x is None:
            raise StoreError(f"{where}: {kind} on unknown id {eid}")
        elif kind not in shapes:
            raise StoreError(f"{where}: unknown ev {kind!r}")
        elif x.get("status", "pending") != "pending":  # an item; a note has no status
            raise StoreError(f"{where}: {kind} of {eid}, which is {x['status']}")
        _shape(ev["f"], shapes[kind], where)
        x.update(_fields(ev, rel))
        if x.get("type", ITEM_TYPES[0]) not in ITEM_TYPES:
            raise StoreError(f"{where}: unknown type {x['type']!r}")
        x["updated"] = ev["ts"]
        x["history"].append(
            {"ts": ev["ts"], "who": ev["who"], "ev": ev["ev"], "f": ev["f"]}
        )
    return out


def _fields(ev: _StoreLine, rel: str) -> Record:
    """The fields that the line `ev` of the store `rel` gives its note or item."""
    f: Record = ev["f"]
    on: dict[str, str] = core.numbers.on_field(ev)
    if ev["ev"] == "add":
        start: Record = (
            {"author": ev["who"], "removed": False}
            if rel == constants.NOTES_REL
            else {"status": "pending", "entry": ""}
        )
        # `_shape` has seen to it that f has the fields of an add and no other
        return {**f, **start, "created": ev["ts"], "history": [], "on": on}
    if ev["ev"] == "edit":
        return {**f, "on": on}
    if ev["ev"] == "remove":
        return {"removed": True}
    if ev["ev"] == "take":
        return {"status": "migrated", "entry": f["entry"], "on_entry": on}
    return {"status": "dismissed"}


def _read(repo: Path, rel: str) -> dict[str, Record]:
    """The folded store, read without the lock; absent: empty, no file made. A
    reader can catch a half-written last line: one retry (as viewer/answers.py's
    payload)."""
    path: Path = repo / rel
    if not path.is_file():
        return {}
    try:
        return _fold(_bytes(path, rel), rel)
    except StoreError:
        time.sleep(0.05)
        return _fold(_bytes(path, rel), rel)


def _bytes(path: Path, rel: str) -> bytes:
    """What the store file holds; StoreError when it cannot be read."""
    try:
        return path.read_bytes()
    except OSError as e:  # crit2 m2: e.g. mode 000; a StoreError, never a traceback
        raise StoreError(f"{rel}: cannot read: {e.strerror or e}") from None


def read_notes(repo: Path) -> list[Note]:
    """The live notes (HTTP-API NOTE), file order."""
    return list(now(
        repo, [x for x in _read(repo, constants.NOTES_REL).values() if not x["removed"]]
    ))


def read_inbox(repo: Path) -> list[Item]:
    """Every item (HTTP-API ITEM), file order."""
    return list(now(repo, list(_read(repo, constants.INBOX_REL).values())))


def payload(repo: Path) -> Payload:
    """The body of GET /api/notes."""
    return {"notes": read_notes(repo), "inbox": read_inbox(repo)}


# ---- writing ------------------------------------------------------------------------


class Store:
    """A store that is locked and folded (`opened`)."""

    def __init__(self, fh: BinaryIO, rel: str) -> None:
        """Reads and folds the locked file `fh` of the store `rel`."""
        fh.seek(0)
        self._fh: BinaryIO = fh
        self._rel: str = rel
        self._raw: bytes = fh.read()
        self.state: dict[str, Record] = _fold(self._raw, rel)

    def next_id(self, prefix: str) -> str:
        """`<prefix>-<k>`, k = 1 + the highest k in the store."""
        k: int = max((int(i.split("-")[1]) for i in self.state), default=0) + 1
        return f"{prefix}-{k}"

    def write(self, ev: core.change.Event) -> Record:
        """Appends `ev` as one whole line, unless the store would not fold with it;
        the note or item that the line is about."""
        data: bytes = (json.dumps(ev) + "\n").encode("ascii")
        if self._raw and not self._raw.endswith(b"\n"):
            data = b"\n" + data
        self.state = _fold(self._raw + data, self._rel)
        jsonl.lock.write_whole(self._fh, data)
        os.fsync(self._fh.fileno())
        self._raw += data
        return self.state[str(ev["id"])]


@contextlib.contextmanager
def opened(repo: Path, rel: str, missing: str = "") -> Iterator[Store]:
    """The store `rel`, locked for the block. `missing`: the error when the store is
    absent (an edit or a take needs a line already there); without it the store is
    made."""
    path: Path = repo / rel
    if missing and not path.is_file():
        raise ledger.errors.LedgerError(missing)
    try:
        fh: BinaryIO = path.open("ab+")
    except OSError as e:  # crit2 m2
        raise StoreError(f"{rel}: cannot write: {e.strerror or e}") from None
    with fh:
        jsonl.lock.lock(fh)
        try:
            yield Store(fh, rel)
        finally:
            jsonl.lock.unlock(fh)


# ---- the notice ---------------------------------------------------------------------


def notice(repo: Path) -> str:
    """R7: `inbox: N pending (rk inbox)` while N >= 1 items are pending, the
    error line for a broken store, else ''."""
    try:
        n: int = sum(
            x["status"] == "pending" for x in _read(repo, constants.INBOX_REL).values()
        )
    except StoreError as e:
        return f"inbox: error: {e}"
    return f"inbox: {n} pending (rk inbox)" if n else ""
