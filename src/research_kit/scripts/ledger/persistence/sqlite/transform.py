"""An entry as rows of the tables, with its words, links and files."""

from __future__ import annotations

import json
import posixpath
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict
from datetime import datetime
from typing import NamedTuple, cast

from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types

MAX_NUM: int = 2**63 - 1  # the highest number a column holds

# replaced only in words (reported by suspects() and chains(), never changed);
# the wording itself: core.entry_types.wording.says_replaces
CHAIN_WORDS: int = 4  # same subject: titles share this many leading words
CHAIN_CHARS: int = 25  # and that shared start is at least this long

# an anchor stands in the last part of a path; a folder may have a # in its name
_REF_TAIL_RE: re.Pattern[str] = re.compile(r"(#[^/]*|:\d+(-\d+)?)$")

# after a shared title start: a number or a commit hash marks one-off records
_ONE_OFF_RE: re.Pattern[str] = re.compile(r"\d+|(?=[0-9a-f]*\d)[0-9a-f]{7,40}")
CITING: str = "('link', 'supersedes')"  # link kinds that count for `cited`
WORD_RE: re.Pattern[str] = re.compile(r"[^\W_]+")


def instant(ts: str) -> float:
    """The time `ts` in seconds, so that times from two time zones compare; a day, or a
    time without a zone, is local, and what is no time comes before all others."""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


# ---- the rows of an entry -----------------------------------------------------------
class Key(NamedTuple):
    """What an entry has in the index and not in its fold: its row number, which goes by
    the order the entries were added, and its fixed id."""

    rid: int
    uid: str


def norm_path(path: str, ref: bool = False) -> str:
    """A stored path in the one form the `files` table keeps: posix, normalised;
    a ref's `:line` or `#anchor` suffix cut."""
    p: str = path.replace("\\", "/").strip()
    if ref:
        p = _REF_TAIL_RE.sub("", p)
    p = posixpath.normpath(p) if p else ""
    return "" if p == "." else p


def path_names(path: str) -> tuple[str, str]:
    """What `path` may mean in `files`: a file of that whole name, else the file
    without the `:line` or `#anchor` suffix."""
    return norm_path(path), norm_path(path, ref=True)


def note_text(e: core.entry.Entry) -> str:
    """The note of a folded entry as it is searched: with what caused a decision
    and what it turned down (`because`, `rejected`)."""
    more: list[object] = [e.extra.get(k) for k in ("because", "rejected")]
    return "\n".join([str(e.note), *(str(x) for x in more if x)])


def _text(x: object) -> str:
    """`x` when it is a text, else '': a field that a hand-written line may hold as
    anything."""
    return x if isinstance(x, str) else ""


def _entry_row(rid: int, uid: str, e: core.entry.Entry) -> tuple[object, ...]:
    """The row of `entries` for a folded entry with the fixed id `uid`."""
    prefix, _, num = e.id.partition("-")
    return (
        rid, str(e.id), e.type, e.title, e.status, e.owner, e.stage,
        _text(e.extra.get("legacy_id")), e.created, e.updated,
        int(e.extra.get("pin") is True),
        int(e.type == "decision" and e.status == "done"),
        _text(e.extra.get("milestone")), 0,  # cited: recount fills it
        e.lines[0], e.lines[-1],
        json.dumps(asdict(e)),  # keys in the order of the fold: commands print them so
        uid, prefix, min(int(num), MAX_NUM), instant(e.created),
    )


def _link_rows(eid: str, e: core.entry.Entry) -> list[tuple[str, str, str]]:
    """The rows of `links` that a folded entry gives, chains aside (`rechain`)."""
    links: list[tuple[str, str, str]] = [(eid, str(x), "link") for x in e.links]
    for kind in ("supersedes", "superseded_by"):
        if other := _text(e.extra.get(kind)):
            links.append((eid, other, kind))
    links += [(eid, x, "fixes") for x in entry_types.status.fixes(e)]
    links += [(eid, x, "rests_on") for x in entry_types.basis.rests_on(e)]
    if e.type == "decision":  # whether both are in force: suspects()
        links += [  # one field at a time, as the add-time note (DB-145)
            (eid, x, "says-replaces")
            for said in (e.title, e.note, e.desc)
            for x in entry_types.wording.says_replaces(str(said))
            if x != eid
        ]
    return links


def _file_rows(eid: str, e: core.entry.Entry) -> list[tuple[str, str, str]]:
    """The rows of `files` for a folded entry: changed files, old names, refs."""
    files: list[tuple[str, str, str]] = []
    for x in e.files:
        files.append((eid, norm_path(str(x["path"])), "file"))
        files.append((eid, norm_path(str(x["old"])), "old"))
    files += [
        (eid, norm_path(str(r), ref=True), "ref")
        for r in e.refs if core.refs.is_path(str(r))
    ]
    return [f for f in files if f[1]]


def _event_row(n: int, ev: core.change.Event) -> tuple[object, ...]:
    """The row of `events` for the ledger line with the number `n`."""
    # the fold has refused a line whose f is no object
    f: dict[str, object] = cast("dict[str, object]", ev["f"])
    keys: list[str] = ["unpin" if k == "pin" and f[k] is False else k for k in f]
    return (
        n, ev["ts"], ev["who"], ev["ev"], ev["id"], _text(ev.get("sid")),
        _text(f.get("status")), ",".join(sorted(keys)),
    )


def _fts_row(rid: int, e: core.entry.Entry) -> tuple[object, ...]:
    """The words of an entry for the full-text table."""
    return rid, e.title, _text(e.extra.get("legacy_id")), e.desc, note_text(e)


def write_rows(
    con: sqlite3.Connection, state: core.entry.State, keys: dict[str, Key],
    events: list[core.change.Line], with_fts: bool,
) -> set[str]:
    """Insert the rows of the entries `state`, each under its key, and of `events`
    (inside the caller's transaction; rows they replace are already deleted). Returns
    the ids the entries link to: their `cited` is to be recounted."""
    folded: list[tuple[int, core.entry.Entry]] = [
        (keys[eid].rid, e) for eid, e in state.items()
    ]
    links: list[tuple[str, str, str]] = [
        x for _, e in folded for x in _link_rows(str(e.id), e)
    ]
    con.executemany(
        f"INSERT OR REPLACE INTO entries VALUES ({', '.join('?' * 21)})",
        [_entry_row(rid, keys[e.id].uid, e) for rid, e in folded],
    )
    con.executemany(
        "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [_event_row(n, ev) for n, ev in events],
    )
    con.executemany("INSERT OR IGNORE INTO links VALUES (?, ?, ?)", links)
    con.executemany(
        "INSERT OR IGNORE INTO files VALUES (?, ?, ?)",
        [x for _, e in folded for x in _file_rows(str(e.id), e)],
    )
    if with_fts:
        con.executemany(
            "INSERT INTO fts(rowid, title, label, desc, note) VALUES (?, ?, ?, ?, ?)",
            [_fts_row(rid, e) for rid, e in folded],
        )
    return {dst for _, dst, _ in links}


def clear_fts(con: sqlite3.Connection, rids: Iterable[int] | None = None) -> bool:
    """Deletes the rows `rids` of the full-text table, or all; False when the table is
    from a Python that had FTS5 and this one has none. Comes before `entries` changes:
    the table has not kept the texts and must be told which words go."""
    try:
        if rids is None:
            con.execute("INSERT INTO fts(fts) VALUES ('delete-all')")
        else:
            con.executemany(
                "INSERT INTO fts(fts, rowid, title, label, desc, note) "
                "VALUES ('delete', ?, ?, ?, ?, ?)",
                [
                    _fts_row(rid, core.entry.Entry(**json.loads(r["json"])))
                    for rid in rids for r in con.execute(
                        "SELECT json FROM entries WHERE rid = ?", (rid,)
                    )
                ],
            )
    except sqlite3.OperationalError as e:
        if "fts5" not in str(e):
            raise
        return False
    return True


def recount(con: sqlite3.Connection, ids: Iterable[str] | None = None) -> None:
    """Set `cited` (the entries that link to it) for `ids`, or for all."""
    sql: str = (
        "UPDATE entries SET cited = (SELECT count(DISTINCT src) FROM links "
        f"WHERE dst = entries.id AND src != dst AND kind IN {CITING})"
    )
    if ids is None:
        con.execute(sql)
    else:
        con.executemany(sql + " WHERE id = ?", [(i,) for i in ids])


def _same_subject(
    a: tuple[tuple[str, ...], sqlite3.Row], b: tuple[tuple[str, ...], sqlite3.Row]
) -> bool:
    """Two titles (as word tuples) start alike enough to be one subject, and
    are no one-off records (a number or commit hash follows the shared start,
    or the two carry different milestones)."""
    k: int = 0
    while k < min(len(a[0]), len(b[0])) and a[0][k] == b[0][k]:
        k += 1
    if k < CHAIN_WORDS or len(" ".join(a[0][:k])) < CHAIN_CHARS:
        return False
    if any(len(t) > k and _ONE_OFF_RE.fullmatch(t[k]) for t in (a[0], b[0])):
        return False
    marks: set[str] = {a[1]["milestone"], b[1]["milestone"]}
    return not (len(marks) == 2 and "" not in marks)


def rechain(con: sqlite3.Connection) -> None:
    """Rewrite the `chain` links: among the decisions in force whose titles
    share a start (`_same_subject`), newest -> each older one."""
    # ponytail: every chain recomputed on each sync (one sort of the titles in
    # force); a keyed table when that shows in the sync timings
    con.execute("DELETE FROM links WHERE kind = 'chain'")
    items: list[tuple[tuple[str, ...], sqlite3.Row]] = sorted(
        (
            (tuple(WORD_RE.findall(r["title"].lower())), r)
            for r in con.execute(
                "SELECT rid, id, title, created, milestone FROM entries "
                "WHERE inforce = 1"
            )
        ),
        key=lambda x: (x[0], x[1]["rid"]),
    )
    groups: list[list[sqlite3.Row]] = []
    for k, item in enumerate(items):  # sorted: one subject stands side by side
        if k and _same_subject(items[k - 1], item):
            groups[-1].append(item[1])
        else:
            groups.append([item[1]])
    links: list[tuple[str, str, str]] = []
    for g in groups:
        newest: sqlite3.Row = max(g, key=lambda r: (instant(r["created"]), r["rid"]))
        links += [(newest["id"], r["id"], "chain") for r in g if r is not newest]
    con.executemany("INSERT OR IGNORE INTO links VALUES (?, ?, ?)", links)


def entry(con: sqlite3.Connection, eid: str) -> dict[str, object] | None:
    """The stored fold state of one entry (dataclasses.asdict of the kit's
    Entry, its `lines` as the index numbers them, `_by_time`), or None."""
    row: sqlite3.Row | None = con.execute(
        "SELECT json FROM entries WHERE id = ?", (eid,)
    ).fetchone()
    return None if row is None else json.loads(row["json"])


def docs(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(id, title and desc) per entry in rid order: the one text a semantic
    provider embeds and scores (vectors.py stores its sha1)."""
    return [
        (r["id"], f"{r['title']} {json.loads(r['json']).get('desc', '')}".strip())
        for r in con.execute("SELECT id, title, json FROM entries ORDER BY rid")
    ]
