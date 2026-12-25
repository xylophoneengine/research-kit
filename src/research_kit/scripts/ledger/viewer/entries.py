"""What the viewer takes from the ledger: the list, one entry with its lines, the log, a
search over the texts.

The one place of the viewer that reads the index (search/index.py). The index holds
every entry in full, but of a line only which fields it changed: their values come from
the few lines of the entries asked for (`_lines`), never from the whole text. What the
page gets names no line number, no table and no ledger file.
"""

from __future__ import annotations

import collections
import contextlib
import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from research_kit.scripts.ledger import core, search, show, story

_T = TypeVar("_T")
Row = dict[str, object]  # one entry or one line, as the page gets it

LIST_FIELDS: tuple[str, ...] = (
    "id", "type", "title", "status", "owner", "stage", "links", "created", "updated"
)
SET_FIELDS: tuple[str, ...] = ("started", "claim", "unclaimed")  # most have none
LIST_EXTRA: tuple[str, ...] = (
    "legacy_id", "imported", "date", "milestone", "supersedes", "superseded_by",
    "fixes", "then",
)
BEHIND_S: float = 2.0  # how long an answer waits for a session that writes the index

# ---- asking the index ---------------------------------------------------------------


def indexed(repo: Path, ask: Callable[[sqlite3.Connection], _T]) -> _T:
    """What `ask` gives back from the index of `repo`. When the ledger cannot be read
    it is asked once more: another session may have written half of the last line."""
    until: float = time.monotonic() + BEHIND_S
    try:
        return _asked(repo, ask, until)
    except core.model.LedgerError:
        time.sleep(0.05)
    return _asked(repo, ask, until)


def _asked(
    repo: Path, ask: Callable[[sqlite3.Connection], _T], until: float
) -> _T:
    """What `ask` gives back from an index that has caught up with the ledger; the page
    would keep older rows until the next change. LedgerError when another session still
    holds the index at `until`."""
    with contextlib.closing(search.index.open_index(repo)) as con:
        while search.index.sync(con, repo) == "stale":
            if time.monotonic() >= until:
                raise core.model.LedgerError("the index is being rebuilt: ask again")
            time.sleep(0.05)
        return ask(con)


def _some(con: sqlite3.Connection, ids: Iterable[str]) -> core.model.State:
    """Those of the entries `ids` that are there."""
    out: core.model.Folding = {}
    for eid in dict.fromkeys(ids):
        for r in con.execute("SELECT json FROM entries WHERE id = ?", (eid,)):
            out[eid] = core.model.Entry(**json.loads(r["json"]))
    return out


def some(repo: Path, ids: Iterable[str]) -> core.model.State:
    """Those of the entries `ids` that the ledger of `repo` has."""
    return indexed(repo, lambda con: _some(con, ids))


def is_stage(con: sqlite3.Connection, eid: str) -> bool:
    """Whether `eid` is a stage of this ledger."""
    return any(e.type == "stage" for e in _some(con, [eid]).values())


# ---- the list -----------------------------------------------------------------------


@search.query.snapshot
def listed(con: sqlite3.Connection, repo: Path) -> Row:
    """Every entry with the fields that a list, a board or a link shows; the types; the
    plan."""
    led: story.data.Ledger = story.data.Ledger(con)
    return {
        "repo": str(repo),
        "entries": [_list_row(led, e) for e in led.state.values()],
        "types": core.model.known_types(repo),
        "plan": plan(led.state),
    }


def plan(state: core.model.State) -> Row:
    """The planned stages in queue order, and the `~NN` that each would get."""
    return {
        "queue": [e.id for e in core.status.plan_queue(state)],
        "forecast": core.status.plan_forecast(state),
    }


def _list_row(led: story.data.Ledger, e: core.model.Entry) -> Row:
    """`e` in the list. What only some entries have is left out where it is empty.
    `text` names the field that tells what `e` is about, for the page to ask for."""
    release: story.shapes.MarkedRelease | None = story.data.release(led, e)
    rare: Row = {
        **{k: getattr(e, k) for k in SET_FIELDS},
        "text": "desc" if e.desc else "note" if e.note else "",
        "status_at": _status_at(led, e),
        "opened_at": _opened_at(led.of[e.id]) if e.type == "stage" else "",
        "released_at": release["ts"] if release else "",
    }
    return {
        **{k: getattr(e, k) for k in LIST_FIELDS},
        "shown": core.status.shown_status(led.state, e),
        "extra": {k: e.extra[k] for k in LIST_EXTRA if e.extra.get(k)},
        **{k: v for k, v in rare.items() if v},
    }


def _status_at(led: story.data.Ledger, e: core.model.Entry) -> str:
    """When `e` got the status it has; "" for one that an import brought with it."""
    line: story.shapes.LogLine = led.ended[e.id]
    return "" if led.imports(line) else line["ts"]


def _opened_at(own: list[story.shapes.LogLine]) -> str:
    """When the planned stage with the lines `own` was opened last: that line gives it
    its numbered title too. "" for one that was never planned."""
    told: list[story.shapes.LogLine] = [v for v in own if v["status"]]
    opened: list[str] = [
        v["ts"] for was, v in zip(told, told[1:])
        if (was["status"], v["status"]) == ("planned", "open")
        and "title" in v["keys"].split(",")
    ]
    return opened[-1] if opened else ""


# ---- the lines of some entries ------------------------------------------------------


def _lines(
    con: sqlite3.Connection, repo: Path, ids: set[str]
) -> dict[str, list[core.model.Event]]:
    """The ledger lines of each of the entries `ids`, the earliest first, as far as the
    index knows them. LedgerError when another ledger has taken the place of the one
    that was indexed."""
    if search.index.weekly(con):  # single lines, by where they stand
        found: dict[str, list[core.model.Line]] = search.partsindex.lines_of(
            con, repo, ids
        )
        return {eid: [ev for _, ev in own] for eid, own in found.items()}
    # what was written since belongs to the next answer: this one shows one state
    (size,) = con.execute("SELECT value FROM meta WHERE key = 'size'").fetchone()
    raw: bytes = core.store.read_file(repo)[0][:int(size)]
    out: dict[str, list[core.model.Event]] = {eid: [] for eid in ids}
    for _, ev in core.store.parse(core.clashes.lines_about(raw, ids)):
        if ev["id"] in out:
            out[str(ev["id"])].append(ev)
    for eid, own in out.items():
        (known,) = con.execute(
            "SELECT count(*) FROM events WHERE id = ?", (eid,)
        ).fetchone()
        if known != len(own):
            raise core.model.LedgerError("the ledger was replaced meanwhile: ask again")
    return out


def meta(ev: core.model.Event) -> Row:
    """kit, sid, rules of a ledger line; a key of the wrong type is left out."""
    out: Row = {k: ev[k] for k in ("kit", "sid") if isinstance(ev.get(k), str)}
    r: object = ev.get("rules")
    if isinstance(r, dict) and all(isinstance(v, str) for v in r.values()):
        out["rules"] = r
    return out


def _told(own: list[core.model.Event]) -> list[Row]:
    """The lines `own` of one entry for the page. A claim that was given up says in
    `held` which session had it: the page may have no other line of the entry."""
    out: list[Row] = []
    held: str = ""
    for ev in own:
        row: Row = {**{k: ev[k] for k in ("ts", "who", "ev", "id", "f")}, **meta(ev)}
        f: object = ev["f"]
        if ev["ev"] == "claim" and isinstance(f, dict):
            if not f["session"]:
                row["held"] = held
            held = f["session"] or held
        out.append(row)
    return out


@search.query.snapshot
def full(con: sqlite3.Connection, repo: Path, eid: str) -> Row | None:
    """The entry `eid` with all its fields, and its lines; None when it is not there."""
    state: core.model.State = _some(con, [eid])
    if eid not in state:
        return None
    e: core.model.Entry = state[eid]
    # an entry may show the status of its stage
    fields: Row = show.views.entry_json({**_some(con, [e.stage]), **state}, e)
    del fields["lines"]
    return {"entry": fields, "events": _told(_lines(con, repo, {eid})[eid])}


# ---- the log ------------------------------------------------------------------------


@dataclass(frozen=True)
class Piece:
    """Which part of the log is asked for."""

    ids: frozenset[str]  # only the lines of these entries; none given: of all
    skip: int
    limit: int
    oldest: bool  # the oldest line first


@search.query.snapshot
def log(con: sqlite3.Connection, repo: Path, piece: Piece) -> Row:
    """One piece of the log, day by day and by time within a day: its lines, each with
    its `day`, and how many there are in all. An `add` comes without its fields, which
    the log does not show."""
    led: story.data.Ledger = story.data.Ledger(con)
    seen: collections.Counter[str] = collections.Counter()
    # day, time, entry, which of its lines
    found: list[tuple[str, float, str, int]] = []
    for v in led.rows:
        eid: str = v["id"]
        if not piece.ids or eid in piece.ids:
            found.append((_day(led, v), search.index.instant(v["ts"]), eid, seen[eid]))
        seen[eid] += 1
    found.sort(key=lambda x: x[:2], reverse=not piece.oldest)
    part: list[tuple[str, float, str, int]] = found[piece.skip:][:piece.limit]
    told: dict[str, list[Row]] = {
        eid: _told(own) for eid, own in _lines(con, repo, {x[2] for x in part}).items()
    }
    rows: list[Row] = [{**told[eid][n], "day": day} for day, _, eid, n in part]
    return {
        "events": [{**r, "f": {}} if r["ev"] == "add" else r for r in rows],
        "total": len(found),
    }


def _day(led: story.data.Ledger, v: story.shapes.LogLine) -> str:
    """The local day that the line `v` stands under: an entry with a `date` of its own
    was added on that one."""
    own: object = led.state[v["id"]].extra.get("date") if v["ev"] == "add" else None
    return own if isinstance(own, str) else story.data.minute(v["ts"])[:10]


# ---- a search over what the list does not hold --------------------------------------


@dataclass(frozen=True)
class Wanted:
    """What an entry must hold; "" asks for nothing."""

    text: str = ""  # anywhere in its texts, in any case
    file: str = ""  # a part of a path it changed or refers to
    whole: bool = False  # `file` is the whole path
    commit: str = ""  # the start of a hash, or more of it than the ledger holds

    def fits(self, e: core.model.Entry) -> bool:
        """Whether `e` holds all of it."""
        return self._says(e) and self._touches(e) and self._holds_commit(e)

    def _says(self, e: core.model.Entry) -> bool:
        """Whether one of the texts of `e` has `text` in it."""
        texts: list[object] = [
            e.id, e.title, e.desc, e.note, e.extra.get("legacy_id"),
            e.extra.get("source"),
        ]
        want: str = self.text.strip().lower()
        return any(isinstance(x, str) and want in x.lower() for x in texts)

    def _touches(self, e: core.model.Entry) -> bool:
        """Whether `e` changed `file` or refers to it."""
        paths: list[str] = [str(f[k]) for f in e.files for k in ("path", "old")]
        if self.whole:
            parts: tuple[str, str] = (f"{self.file}:", f"{self.file}#")
            return self.file in [*paths, *e.refs] or any(
                r.startswith(parts) for r in e.refs
            )
        want: str = re.sub(r"^(\./)+|(?<=.):\d+$", "", self.file.strip()).lower()
        return not want or any(want in x.lower() for x in [*paths, *e.refs])

    def _holds_commit(self, e: core.model.Entry) -> bool:
        """Whether `commit` is one of `e`."""
        want: str = self.commit.strip().lower()
        hashes: list[str] = [
            h.lower() for h in (*e.commits, *(str(f["commit"]) for f in e.files)) if h
        ]
        return not want or any(
            h.startswith(want) or want.startswith(h) for h in hashes
        )


def matching(con: sqlite3.Connection, want: Wanted) -> list[str]:
    """The ids of the entries that hold what is wanted, in ledger order."""
    return [e.id for e in story.data.entries(con).values() if want.fits(e)]
