"""What the viewer takes from the ledger: the list, one entry with its lines, the log, a
search over the texts.

The one place of the viewer that reads the index (persistence/sqlite). The index holds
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

from research_kit.scripts import ledger
from research_kit.scripts.ledger import (
    core,
    git,
    persistence,
    project,
    reports,
    search,
    trace,
)
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite

_T = TypeVar("_T")
Row = dict[str, object]  # one entry or one line, as the page gets it

LIST_FIELDS: tuple[str, ...] = (
    "id", "type", "title", "status", "owner", "stage", "links", "created", "updated"
)
SET_FIELDS: tuple[str, ...] = ("started", "claim", "unclaimed")  # most have none
LIST_EXTRA: tuple[str, ...] = (
    "legacy_id", "imported", "date", "milestone", "supersedes", "superseded_by",
    "fixes", "then", "rests_on",
)
BEHIND_S: float = 2.0  # how long an answer waits for a session that writes the index

# ---- asking the index ---------------------------------------------------------------


def indexed(repo: Path, ask: Callable[[sqlite3.Connection], _T]) -> _T:
    """What `ask` gives back from the index of `repo` when that has caught up with the
    ledger; the page would keep older rows until the next change. LedgerError when
    another session holds the index for longer than BEHIND_S."""
    until: float = time.monotonic() + BEHIND_S
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        while persistence.reading.sync(con, repo) == "stale":
            if time.monotonic() >= until:
                raise ledger.errors.LedgerError("the index is being rebuilt: ask again")
            time.sleep(0.05)
        return ask(con)


def _some(con: sqlite3.Connection, ids: Iterable[str]) -> core.entry.State:
    """Those of the entries `ids` that are there."""
    out: core.entry.Folding = {}
    for eid in dict.fromkeys(ids):
        for r in con.execute("SELECT json FROM entries WHERE id = ?", (eid,)):
            out[eid] = core.entry.Entry(**json.loads(r["json"]))
    return out


def some(repo: Path, ids: Iterable[str]) -> core.entry.State:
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
    led: trace.data.Ledger = trace.data.Ledger(con)
    return {
        "repo": str(repo),
        "entries": [_list_row(led, e) for e in led.state.values()],
        "types": project.config.known_types(repo),
        "plan": plan(led.state),
        "trouble": sqlite.check.unread(con),
    }


def plan(state: core.entry.State) -> Row:
    """The planned stages in queue order, and the `~NN` that each would get."""
    return {
        "queue": [e.id for e in entry_types.stage.plan_queue(state)],
        "forecast": entry_types.stage.plan_forecast(state),
    }


def _list_row(led: trace.data.Ledger, e: core.entry.Entry) -> Row:
    """`e` in the list. What only some entries have is left out where it is empty.
    `text` names the field that tells what `e` is about, for the page to ask for;
    `gone` has the decisions behind a "check again" mark: finished work has none."""
    release: trace.shapes.MarkedRelease | None = trace.data.release(led, e)
    rare: Row = {
        **{k: getattr(e, k) for k in SET_FIELDS},
        "text": "desc" if e.desc else "note" if e.note else "",
        "status_at": _status_at(led, e),
        "opened_at": _opened_at(led.of[e.id]) if e.type == "stage" else "",
        "released_at": release["ts"] if release else "",
        "check_again": entry_types.basis.mark(led.state, e),
        "gone": entry_types.basis.gone(led.state, e)
        if entry_types.basis.is_live(e)
        else [],
    }
    return {
        **{k: getattr(e, k) for k in LIST_FIELDS},
        "shown": entry_types.status.shown_status(led.state, e),
        "extra": {k: e.extra[k] for k in LIST_EXTRA if e.extra.get(k)},
        **{k: v for k, v in rare.items() if v},
    }


def _status_at(led: trace.data.Ledger, e: core.entry.Entry) -> str:
    """When `e` got the status it has; "" for one that an import brought with it."""
    line: trace.shapes.LogLine = led.ended[e.id]
    return "" if led.imports(line) else line["ts"]


def _opened_at(own: list[trace.shapes.LogLine]) -> str:
    """When the planned stage with the lines `own` was opened last: that line gives it
    its numbered title too. "" for one that was never planned."""
    told: list[trace.shapes.LogLine] = [v for v in own if v["status"]]
    opened: list[str] = [
        v["ts"] for was, v in zip(told, told[1:])
        if (was["status"], v["status"]) == ("planned", "open")
        and "title" in v["keys"].split(",")
    ]
    return opened[-1] if opened else ""


# ---- the lines of some entries ------------------------------------------------------


def _lines(
    con: sqlite3.Connection, repo: Path, ids: set[str]
) -> dict[str, list[core.change.Event]]:
    """The ledger lines of each of the entries `ids`, the earliest first, as far as the
    index knows them. LedgerError when another ledger has taken the place of the one
    that was indexed."""
    found: dict[str, list[core.change.Line]] = sqlite.lines.lines_of(con, repo, ids)
    return {eid: [ev for _, ev in own] for eid, own in found.items()}


def meta(ev: core.change.Event) -> Row:
    """kit, sid, rules of a ledger line; a key of the wrong type is left out."""
    out: Row = {k: ev[k] for k in ("kit", "sid") if isinstance(ev.get(k), str)}
    r: object = ev.get("rules")
    if isinstance(r, dict) and all(isinstance(v, str) for v in r.values()):
        out["rules"] = r
    return out


def _told(own: list[core.change.Event]) -> list[Row]:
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
    state: core.entry.State = _some(con, [eid])
    if eid not in state:
        return None
    e: core.entry.Entry = state[eid]
    # an entry may show the status of its stage
    fields: Row = reports.views.entry_json({**_some(con, [e.stage]), **state}, e)
    del fields["lines"]
    own: list[core.change.Event] = _lines(con, repo, {eid})[eid]
    if not e.unclaimed and reports.views.paused_reason(own):
        fields["paused"] = True
    told: list[Row] = _told(own)
    _words(e, told, not project.config.own_event(repo))
    return {"entry": fields, "events": told}


def _words(e: core.entry.Entry, told: list[Row], events: bool) -> None:
    """Says at each line of `e` that changes its status what it did, in the words of
    the story (`did`), and which line opened a planned stage and so gave it its
    numbered title (`opens`). `events`: as in `trace.overview.happened`."""
    was: str = ""
    for row in told:
        f: object = row["f"]
        now: object = f.get("status") if isinstance(f, dict) else None
        if not isinstance(f, dict) or not isinstance(now, str) or not now:
            continue
        if row["ev"] == "set":
            row["did"] = trace.overview.happened(e, now, "set", was, events)[1]
        if (was, now) == ("planned", "open") and "title" in f:
            row["opens"] = True
        was = now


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
    led: trace.data.Ledger = trace.data.Ledger(con)
    seen: collections.Counter[str] = collections.Counter()
    # day, time, entry, which of its lines
    found: list[tuple[str, float, str, int]] = []
    for v in led.rows:
        eid: str = v["id"]
        if not piece.ids or eid in piece.ids:
            found.append(
                (_day(led, v), sqlite.transform.instant(v["ts"]), eid, seen[eid])
            )
        seen[eid] += 1
    found.sort(key=lambda x: x[:2])
    if not piece.oldest:  # turned as a whole: lines of one second change places too
        found.reverse()
    part: list[tuple[str, float, str, int]] = found[piece.skip:][:piece.limit]
    told: dict[str, list[Row]] = {
        eid: _told(own) for eid, own in _lines(con, repo, {x[2] for x in part}).items()
    }
    rows: list[Row] = [{**told[eid][n], "day": day} for day, _, eid, n in part]
    return {
        "events": [{**r, "f": {}} if r["ev"] == "add" else r for r in rows],
        "total": len(found),
    }


def _day(led: trace.data.Ledger, v: trace.shapes.LogLine) -> str:
    """The local day that the line `v` stands under: an entry with a `date` of its own
    was added on that one."""
    own: object = led.state[v["id"]].extra.get("date") if v["ev"] == "add" else None
    return own if isinstance(own, str) else trace.data.minute(v["ts"])[:10]


# ---- a search over what the list does not hold --------------------------------------


@dataclass(frozen=True)
class Wanted:
    """What an entry must hold; "" asks for nothing."""

    text: str = ""  # anywhere in its texts, in any case
    file: str = ""  # a part of a path it changed or refers to
    whole: bool = False  # `file` is the whole path
    commit: str = ""  # the start of a hash, or more of it than the ledger holds

    def fits(self, e: core.entry.Entry) -> bool:
        """Whether `e` holds all of it."""
        return self._says(e) and self._touches(e) and self._holds_commit(e)

    def _says(self, e: core.entry.Entry) -> bool:
        """Whether one of the texts of `e` has `text` in it."""
        texts: list[object] = [
            e.id, e.title, e.desc, e.note, e.extra.get("legacy_id"),
            e.extra.get("source"),
        ]
        want: str = self.text.strip().lower()
        return any(isinstance(x, str) and want in x.lower() for x in texts)

    def _touches(self, e: core.entry.Entry) -> bool:
        """Whether `e` changed `file` or refers to it."""
        paths: list[str] = [str(f[k]) for f in e.files for k in ("path", "old")]
        if self.whole:
            parts: tuple[str, str] = (f"{self.file}:", f"{self.file}#")
            return self.file in [*paths, *e.refs] or any(
                r.startswith(parts) for r in e.refs
            )
        want: str = re.sub(r"^(\./)+|(?<=.):\d+$", "", self.file.strip()).lower()
        return not want or any(want in x.lower() for x in [*paths, *e.refs])

    def _holds_commit(self, e: core.entry.Entry) -> bool:
        """Whether `commit` is one of `e`."""
        want: str = self.commit.strip().lower()
        hashes: list[str] = [
            h.lower() for h in (*e.commits, *(str(f["commit"]) for f in e.files)) if h
        ]
        return not want or any(
            h.startswith(want) or want.startswith(h) for h in hashes
        )


@search.query.snapshot
def origin(con: sqlite3.Connection, repo: Path, path: str) -> dict[str, str]:
    """Where the file `path` comes from: `made`, the first entry that names it, if that
    is a task that did not find it there already; `because`, that task's reason; and
    `checked`, the newest finished review that links it. What the ledger does not tell
    is left out; all of it without `made`."""
    state: core.entry.State = trace.data.entries(con)
    wanted: Wanted = Wanted(file=path, whole=True)
    first: core.entry.Entry | None = next(
        (e for e in state.values() if wanted.fits(e)), None
    )
    if first is None or first.type != "task":
        return {}
    how: set[object] = {f["status"] for f in first.files if f["path"] == path}
    if how and "A" not in how:  # git: the file was there before
        return {}
    reason: str = entry_types.basis.Reasons(
        state, git.commits.rk_events(repo, state)
    ).of(first.id)[0]
    checks: list[str] = [
        e.id for e in state.values()
        if e.status == "done" and entry_types.status.is_review(e)
        and first.id in e.links
    ]
    found: dict[str, str] = {
        "made": first.id, "because": reason, "checked": checks[-1] if checks else "",
    }
    return {k: v for k, v in found.items() if v}


def matching(con: sqlite3.Connection, want: Wanted) -> list[str]:
    """The ids of the entries that hold what is wanted, in ledger order."""
    return [e.id for e in trace.data.entries(con).values() if want.fits(e)]
