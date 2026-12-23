"""Derived SQLite index of pm/ledger.jsonl for research-kit: folded entries,
one row per ledger line, link and file tables, a full-text table when this
Python's SQLite has FTS5, the per-session `shown` table, and the `vectors`
table of vectors.py (kept like `shown`).

The ledger stays the only source of truth: the index lives next to it in
`pm/.index/` (`index_dir`; the folder ignores itself for git; $RK_INDEX_DIR
moves it elsewhere) and can be deleted at any time. `sync` compares the ledger's size
with the size the index was built from: equal means fresh (one stat, the
ledger is not read); a grown ledger whose indexed part is untouched gets only
its new lines folded; anything else is a full rebuild. The fold is the kit's
own: ledger.py is loaded lazily and only to fold. A last line still being
written (no newline, not yet JSON) waits for the next sync. Standard library
only.
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
import os
import posixpath
import re
import sqlite3
import sys
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar

_T = TypeVar("_T")
# 2: entries.milestone, entries.cited, link kind says-replaces
# 3: no says-replaces link for a denied wording ("does not replace D-1"): same
#    tables, other rows, so an index of 2 is rebuilt
# 4: a denial anywhere in the clause, "no longer" and "was D-n" only in their
#    explicit forms (DB-138): other rows again
# 5: "instead of / rather than replacing", e.g., questions, conditions and
#    quoted wording are no claim (ledger.says_replaces, DB-139..DB-143)
# 6: title, note and desc are read one at a time; "May" inside a clause is the
#    month (DB-145, DB-146)
# 7: "May" is the month only next to a date, a single quote ends at its clause,
#    a passive "replaced ... by D-n" is no claim (DB-154, DB-144, DB-147)
# 8: a single quote runs to its mark on the line again (DB-144 an accepted
#    miss), the passive "by" also over a line end, "5 May" is the month
# 9: only a stand-alone day number before "May" is a date, not "D-5" or "v0.3"
#    (DB-156)
# 10: an event that sets pin to false has the key `unpin`, not `pin` (DB-162)
# 11: vectors table, kept like shown
# 12: fts.note also holds `because` and `rejected` of a decision (D-636)
# 13: events.line, first_line and last_line go by the times of the lines (`_by_time`)
# 14: files.path of a ref keeps a "#" in a folder name: other rows
SCHEMA: int = 14
LEDGER_REL: str = "pm/ledger.jsonl"
INDEX_FILE: str = "index.sqlite"
DIR_ENV: str = "RK_INDEX_DIR"
LOCAL_DIR: str = ".index"  # next to the ledger when $RK_INDEX_DIR is unset
MEND_FILE: str = "mend.lock"  # empty; locked by who deletes a damaged index
IGNORE_FILE: str = ".gitignore"
FTS_ENV: str = "RK_INDEX_FTS"  # "0" forces the scan backend
SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[1] / "VERSION"
LOCK_TIMEOUT_S: float = 0.25  # wait for another session's sync, then go stale
SHOWN_DAYS: int = 30  # `shown` rows older than this go on a full rebuild
GUARD_BYTES: int = 256
DERIVED: tuple[str, ...] = ("entries", "events", "links", "files")
# the six ranking constants (design 3.3); only the scenario lane tunes them
W_PIN: float = 1.0
W_STAGE: float = 0.5
W_INFORCE: float = 0.25
W_CITED: float = 0.1  # per entry that links to it, CITED_CAP at most
CITED_CAP: int = 5
BODY: float = 0.6  # a term matched outside title and label
GATE_REL: float = 0.34  # the prompt hook's floor on `rel`
# replaced only in words (reported by suspects() and chains(), never changed);
# the wording itself: ledger.says_replaces
CHAIN_WORDS: int = 4  # same subject: titles share this many leading words
CHAIN_CHARS: int = 25  # and that shared start is at least this long
TERM_MIN: int = 3
TERMS_MAX: int = 40
TERMS_KEPT: int = 12
# reciprocal-rank fusion with a semantic provider, equal weights (D-318)
RRF_K: int = 60
MENTION: str = "="  # prefix in Hit.terms of an exact mention (id, label, path)
VIA: str = "via "  # prefix of Hit.why: the linked entry that names the file

_DDL: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS entries("
    "rid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, "
    "title TEXT NOT NULL, status TEXT NOT NULL, owner TEXT NOT NULL, "
    "stage TEXT NOT NULL, label TEXT NOT NULL, created TEXT NOT NULL, "
    "updated TEXT NOT NULL, pin INTEGER NOT NULL, inforce INTEGER NOT NULL, "
    "milestone TEXT NOT NULL, cited INTEGER NOT NULL, "
    "first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, json TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS entries_type ON entries(type, status)",
    "CREATE TABLE IF NOT EXISTS events("
    "line INTEGER PRIMARY KEY, ts TEXT NOT NULL, who TEXT NOT NULL, "
    "ev TEXT NOT NULL, id TEXT NOT NULL, sid TEXT NOT NULL, status TEXT NOT NULL, "
    "keys TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS events_sid ON events(sid, line)",
    "CREATE INDEX IF NOT EXISTS events_id ON events(id, line)",
    "CREATE TABLE IF NOT EXISTS links(src TEXT NOT NULL, dst TEXT NOT NULL, "
    "kind TEXT NOT NULL, PRIMARY KEY(src, dst, kind))",
    "CREATE INDEX IF NOT EXISTS links_dst ON links(dst)",
    "CREATE TABLE IF NOT EXISTS files(id TEXT NOT NULL, path TEXT NOT NULL, "
    "kind TEXT NOT NULL, PRIMARY KEY(id, path, kind))",
    "CREATE INDEX IF NOT EXISTS files_path ON files(path)",
    "CREATE TABLE IF NOT EXISTS shown(sid TEXT NOT NULL, key TEXT NOT NULL, "
    "ts TEXT NOT NULL, PRIMARY KEY(sid, key))",
    # vectors.py's rows: v = dim float32 LE, text_hash = sha1 of docs()'s text
    "CREATE TABLE IF NOT EXISTS vectors(id TEXT NOT NULL, model TEXT NOT NULL, "
    "dim INT NOT NULL, text_hash TEXT NOT NULL, v BLOB NOT NULL, "
    "PRIMARY KEY(id, model))",
)
_FTS_DDL: str = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5("
    "title, label, desc, note, tokenize = 'porter unicode61')"
)
# an anchor stands in the last part of a path; a folder may have a # in its name
_REF_TAIL_RE: re.Pattern[str] = re.compile(r"(#[^/]*|:\d+(-\d+)?)$")
_NON_PATH_RE: re.Pattern[str] = re.compile(r"^(doi|arxiv):", re.I)
# after a shared title start: a number or a commit hash marks one-off records
_ONE_OFF_RE: re.Pattern[str] = re.compile(r"\d+|(?=[0-9a-f]*\d)[0-9a-f]{7,40}")
CITING: str = "('link', 'supersedes')"  # link kinds that count for `cited`


@dataclass(frozen=True)
class Hit:
    id: str
    type: str
    status: str
    owner: str
    stage: str
    title: str
    pin: bool
    inforce: bool
    rel: float
    score: float
    terms: tuple[str, ...]
    why: str = ""  # about_file: "ref" (it names the file) or "via <ID>"
    head: tuple[str, ...] = ()  # those of `terms` matched in title or label
    # fused with a semantic provider only (D-318): rank in the word list
    # without the stage weight and in the vector list (0: not in it), cosine
    word: int = 0
    meaning: int = 0
    cos: float | None = None


SemanticProvider = Callable[[str, list[tuple[str, str]]], list[tuple[str, float]]]
# (query, [(id, text)]) -> [(id, similarity)]; design 3.6


# ---- location, schema, open --------------------------------------------------


# rk.py's loader of a file next to it; rk.py's `_load_sibling` (or ui.py's loader)
# puts it here when it loads this file (DB-213: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _ledger() -> ModuleType:
    """ledger.py next to this file, loaded on first use (a rebuild only) through
    the loader in LOAD under the name the kit's other modules share, so
    LedgerError is one class."""
    if "rk_ledger" in sys.modules:
        return sys.modules["rk_ledger"]
    if not LOAD:
        raise ImportError("rkindex.py needs rk.py's loader for ledger.py: load it "
                          "with rk._load_sibling()")
    return LOAD[0]("rk_ledger", "ledger.py")


@functools.lru_cache(maxsize=None)
def _kit() -> str:
    """The kit version (VERSION), read without loading ledger.py ('unknown' if not)."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def _ledger_path(repo: Path) -> Path:
    return (repo / LEDGER_REL).resolve()


def index_dir(repo: Path) -> Path:
    """`.index` next to the ledger (`pm/.index`, one per project, shared by its
    worktrees). With $RK_INDEX_DIR set: `<that>/<key>`, key = first 16 hex of
    sha256 of the ledger's resolved absolute path."""
    ledger: Path = _ledger_path(repo)
    base: str = os.environ.get(DIR_ENV, "").strip()
    if not base:
        return ledger.parent / LOCAL_DIR
    key: str = hashlib.sha256(str(ledger).encode("utf-8")).hexdigest()
    return Path(base) / key[:16]


def _connect(target: str) -> sqlite3.Connection:
    con: sqlite3.Connection = sqlite3.connect(
        target, timeout=LOCK_TIMEOUT_S, isolation_level=None
    )
    con.row_factory = sqlite3.Row
    return con


def _has_fts(con: sqlite3.Connection) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fts'"
        ).fetchone()
        is not None
    )


def _schema(con: sqlite3.Connection) -> None:
    """Create the tables (derived ones afresh when the stored schema is another
    version); `shown` and `vectors` are never dropped."""
    have: int = con.execute("PRAGMA user_version").fetchone()[0]
    if have == SCHEMA:
        return
    con.execute("BEGIN IMMEDIATE")
    try:
        if have != 0:
            for t in (*DERIVED, "meta", "fts"):
                con.execute(f"DROP TABLE IF EXISTS {t}")
        for ddl in _DDL:
            con.execute(ddl)
        try:
            con.execute(_FTS_DDL)
        except sqlite3.OperationalError:
            pass  # this SQLite has no FTS5: the scan backend answers
        con.execute(f"PRAGMA user_version = {SCHEMA}")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _check(con: sqlite3.Connection) -> None:
    """Read every page of every table; sqlite3.DatabaseError when one is damaged (a
    power cut can do that). `fts` itself is left out: its rows are in the fts_ tables,
    which are read, and the check of a virtual table takes longer than all others."""
    tables: list[str] = [r["name"] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'fts'"
    )]
    for table in tables:
        said: str = con.execute(f"PRAGMA quick_check({table})").fetchone()[0]
        if said != "ok":
            raise sqlite3.DatabaseError(f"{table}: {said}")


def damaged(repo: Path) -> bool:
    """The index file is there and cannot be read whole. One that is locked or that
    may not be opened is not damaged."""
    path: Path = index_dir(repo) / INDEX_FILE
    if not path.is_file():
        return False
    con: sqlite3.Connection | None = None
    try:
        con = _connect(str(path))
        _check(con)
    except sqlite3.OperationalError:
        return False
    except sqlite3.DatabaseError:
        return True
    finally:
        if con is not None:
            con.close()
    return False


def _open_file(repo: Path) -> sqlite3.Connection:
    """The index file's connection, checked, schema in place. sqlite3.Error or OSError
    when it cannot be had. A damaged file is deleted and made anew, once: it holds
    nothing that the ledger does not."""
    folder: Path = index_dir(repo)
    local: bool = not os.environ.get(DIR_ENV, "").strip()
    # in the project: pm/ is there already (the ledger is in it), never made here
    folder.mkdir(mode=0o700, parents=not local, exist_ok=True)
    ignore: Path = folder / IGNORE_FILE
    if local and not ignore.exists():
        ignore.write_bytes(b"*\n")  # git sees nothing in here, this file included
    path: Path = folder / INDEX_FILE
    for attempt in (0, 1):
        was: os.stat_result | None = path.stat() if path.exists() else None
        con: sqlite3.Connection = _connect(str(path))
        try:
            try:
                con.execute("PRAGMA journal_mode = WAL")  # readers never block
                con.execute("PRAGMA synchronous = OFF")  # derived data only
            except sqlite3.OperationalError:
                pass  # locked or read-only: the default journal works too
            _check(con)
            if was and not os.path.samestat(was, path.stat()):
                # another session has built it anew: this is the deleted file, sound
                # only as long as the -wal file of the new one covers it
                con.close()
                continue
            _schema(con)
            return con
        except sqlite3.DatabaseError as e:
            con.close()
            if (
                attempt or isinstance(e, sqlite3.OperationalError)
                or not _delete_damaged(repo)
            ):
                raise
    raise sqlite3.DatabaseError("another session replaces the index file")


def _delete_damaged(repo: Path) -> bool:
    """Deletes the index file if it is still damaged: another session may have built it
    anew since this one looked. False while another one is at it here."""
    path: Path = index_dir(repo) / INDEX_FILE
    with path.with_name(MEND_FILE).open("ab+") as fh:  # closing it frees the lock
        if not _ledger()._try_lock(fh):
            return False
        if damaged(repo):
            for tail in ("", "-wal", "-shm"):
                Path(str(path) + tail).unlink(missing_ok=True)
    return True


def _memory(repo: Path) -> sqlite3.Connection:
    con: sqlite3.Connection = _connect(":memory:")
    _schema(con)
    rebuild(con, repo)
    return con


def is_memory(con: sqlite3.Connection) -> bool:
    """True for the in-memory fallback: `shown` does not outlive the process."""
    return not con.execute("PRAGMA database_list").fetchone()[2]


def open_index(repo: Path, sync: bool = True) -> sqlite3.Connection:
    """The index of `repo`'s ledger, synced unless told not to. Never raises
    for index trouble (no writable dir, a locked or broken file): it falls
    back to an in-memory index. Raises ledger.LedgerError only when the ledger
    itself does not fold. Row factory sqlite3.Row."""
    try:
        con: sqlite3.Connection = _open_file(repo)
        try:
            if not sync or _sync(con, repo) != "stale" or _meta(con).get("size"):
                return con
        except BaseException:
            con.close()
            raise
        con.close()  # locked before its first build: nothing to query yet
    except (sqlite3.Error, OSError):
        pass
    return _memory(repo)


# ---- sync and rebuild --------------------------------------------------------


def _meta(con: sqlite3.Connection) -> dict[str, str]:
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}


def _same_ledger(meta: dict[str, str], path: Path) -> bool:
    """The index was built from this ledger file by this kit version."""
    return meta.get("ledger_path") == str(path) and meta.get("kit") == _kit()


def _fresh(meta: dict[str, str], path: Path) -> bool:
    """Same size and same mtime as when it was indexed (a hand fix that keeps
    the length still moves the mtime)."""
    st: os.stat_result = os.stat(path)
    return (
        _same_ledger(meta, path)
        and meta.get("size") == str(st.st_size)
        and meta.get("mtime") == str(st.st_mtime_ns)
    )


def _begin(con: sqlite3.Connection) -> bool:
    """Take the write lock; False when another session holds it too long."""
    try:
        con.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        if "locked" in str(e) or "busy" in str(e):
            return False
        raise
    return True


def _sync(con: sqlite3.Connection, repo: Path) -> str:
    path: Path = _ledger_path(repo)
    if _fresh(_meta(con), path):
        return "fresh"
    if not _begin(con):
        return "stale"  # another session is writing: the old rows answer
    try:
        meta: dict[str, str] = _meta(con)  # again: it may have synced meanwhile
        how: str = "fresh" if _fresh(meta, path) else _tail(con, path, meta)
        if not how:
            _refill(con, repo)
            how = "rebuild"
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return how


def sync(con: sqlite3.Connection, repo: Path) -> str:
    """Bring the index up to the ledger: 'fresh' (same size: the ledger is not
    read), 'tail' (the ledger grew: only the new lines are folded), 'rebuild'
    (anything else: a shrunk or edited file, another kit, a tail that does
    not fold), or 'stale' when another session holds the write lock."""
    return _sync(con, repo)


def _norm(path: str, ref: bool = False) -> str:
    """A stored path in the one form the `files` table keeps: posix, normalised;
    a ref's `:line` or `#anchor` suffix cut."""
    p: str = path.replace("\\", "/").strip()
    if ref:
        p = _REF_TAIL_RE.sub("", p)
    p = posixpath.normpath(p) if p else ""
    return "" if p == "." else p


def _names(path: str) -> tuple[str, str]:
    """What `path` may mean in `files`: a file of that whole name, else the file
    without the `:line` or `#anchor` suffix."""
    return _norm(path), _norm(path, ref=True)


def _is_path(ref: str) -> bool:
    return "://" not in ref and not _NON_PATH_RE.match(ref)


def _note_text(d: dict[str, Any]) -> str:
    """The note of a folded entry as it is searched: with what caused a decision
    and what it turned down (`because`, `rejected`)."""
    more: list[object] = [d["extra"].get(k) for k in ("because", "rejected")]
    return "\n".join([str(d["note"]), *(str(x) for x in more if x)])


def _rows(
    pairs: Iterable[tuple[int, Any]],
) -> tuple[
    list[tuple[object, ...]], list[tuple[str, str, str]], list[tuple[str, str, str]],
    list[tuple[object, ...]],
]:
    """(entries, links, files, fts) rows of (rid, folded Entry) pairs. The
    Entry class is ledger.py's, loaded at run time: Any here."""
    entries: list[tuple[object, ...]] = []
    links: list[tuple[str, str, str]] = []
    files: list[tuple[str, str, str]] = []
    fts: list[tuple[object, ...]] = []
    for rid, e in pairs:
        d: dict[str, Any] = asdict(e)
        raw_label: object = d["extra"].get("legacy_id")
        label: str = raw_label if isinstance(raw_label, str) else ""
        eid: str = str(d["id"])
        mark: object = d["extra"].get("milestone")
        entries.append((
            rid, eid, d["type"], d["title"], d["status"], d["owner"], d["stage"],
            label, d["created"], d["updated"], int(d["extra"].get("pin") is True),
            int(d["type"] == "decision" and d["status"] == "done"),
            mark if isinstance(mark, str) else "", 0,  # cited: _recount fills it
            d["lines"][0], d["lines"][-1], json.dumps(d, sort_keys=True),
        ))
        links += [(eid, str(x), "link") for x in d["links"]]
        old: object = d["extra"].get("supersedes")
        if isinstance(old, str) and old:
            links.append((eid, old, "supersedes"))
        if d["type"] == "decision":  # whether both are in force: suspects()
            links += [  # one field at a time, as the add-time note (DB-145)
                (eid, x, "says-replaces")
                for f in ("title", "note", "desc")
                for x in _ledger().says_replaces(str(d[f]))
                if x != eid
            ]
        for x in d["files"]:
            files.append((eid, _norm(str(x["path"])), "file"))
            files.append((eid, _norm(str(x["old"])), "old"))
        files += [
            (eid, _norm(str(r), ref=True), "ref") for r in d["refs"] if _is_path(str(r))
        ]
        fts.append((rid, d["title"], label, d["desc"], _note_text(d)))
    return entries, links, [f for f in files if f[1]], fts


def rebuild(con: sqlite3.Connection, repo: Path) -> None:
    """Refill every derived table from the ledger in one transaction; `shown`
    stays, minus rows older than SHOWN_DAYS, and `vectors` stays (a row whose
    text changed is stale: vectors.py embeds it again). ledger.LedgerError
    when the ledger does not fold (nothing is changed then)."""
    con.execute("BEGIN IMMEDIATE")
    try:
        _refill(con, repo)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def _whole(raw: bytes) -> int:
    """How many leading bytes of `raw` are whole ledger lines: all of it when
    it ends with a newline or its last line already parses as JSON; else up
    to the last newline (a line an append is still writing waits)."""
    if not raw or raw.endswith(b"\n"):
        return len(raw)
    cut: int = raw.rfind(b"\n") + 1
    try:
        json.loads(raw[cut:].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return len(raw) if not raw[cut:].strip() else cut
    return len(raw)


def _write(
    con: sqlite3.Connection, pairs: Iterable[tuple[int, Any]],
    events: list[tuple[int, dict[str, Any]]], with_fts: bool,
) -> set[str]:
    """Insert the rows of (rid, Entry) pairs and of `events` (inside the
    caller's transaction; rows they replace are already deleted). Returns
    the ids the pairs link to: their `cited` is to be recounted."""
    entries, links, files, fts = _rows(pairs)
    ev_rows: list[tuple[object, ...]] = []
    for n, ev in events:
        f: dict[str, object] = ev["f"]
        sid: object = ev.get("sid")
        status: object = f.get("status")
        ev_rows.append((
            n, ev["ts"], ev["who"], ev["ev"], ev["id"],
            sid if isinstance(sid, str) else "",
            status if isinstance(status, str) else "",
            ",".join(sorted(
                "unpin" if k == "pin" and f[k] is False else k for k in f
            )),
        ))
    con.executemany(
        "INSERT OR REPLACE INTO entries "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", entries,
    )
    con.executemany("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", ev_rows)
    con.executemany("INSERT OR IGNORE INTO links VALUES (?, ?, ?)", links)
    con.executemany("INSERT OR IGNORE INTO files VALUES (?, ?, ?)", files)
    if with_fts:
        con.executemany(
            "INSERT INTO fts(rowid, title, label, desc, note) VALUES (?, ?, ?, ?, ?)",
            fts,
        )
    return {dst for _, dst, _ in links}


def _recount(con: sqlite3.Connection, ids: Iterable[str] | None = None) -> None:
    """Set `cited` (the entries that link to it) for `ids`, or for all."""
    sql: str = (
        "UPDATE entries SET cited = (SELECT count(DISTINCT src) FROM links "
        f"WHERE dst = entries.id AND src != dst AND kind IN {CITING})"
    )
    if ids is None:
        con.execute(sql)
    else:
        con.executemany(sql + " WHERE id = ?", [(i,) for i in ids])


def _set_meta(
    con: sqlite3.Connection, path: Path, size: int, mtime: int, lines: int,
    last: bytes, with_fts: bool,
) -> None:
    """`size` bytes and `lines` newlines of the ledger are indexed, read when
    its mtime was `mtime`; `last` = the indexed bytes' end, the guard a later
    tail fold checks."""
    now: datetime = datetime.now(timezone.utc)
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", [
        ("ledger_path", str(path)), ("size", str(size)), ("mtime", str(mtime)),
        ("lines", str(lines)),
        ("guard", hashlib.sha256(last[-GUARD_BYTES:]).hexdigest()),
        ("kit", _kit()), ("built", now.isoformat(timespec="seconds")),
        ("fts", "1" if with_fts else "0"),
    ])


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


def _rechain(con: sqlite3.Connection) -> None:
    """Rewrite the `chain` links: among the decisions in force whose titles
    share a start (`_same_subject`), newest -> each older one."""
    # ponytail: every chain recomputed on each sync (one sort of the titles in
    # force); a keyed table when that shows in the sync timings
    con.execute("DELETE FROM links WHERE kind = 'chain'")
    items: list[tuple[tuple[str, ...], sqlite3.Row]] = sorted(
        (
            (tuple(_WORD_RE.findall(r["title"].lower())), r)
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
        newest: sqlite3.Row = max(g, key=lambda r: (r["created"], r["rid"]))
        links += [(newest["id"], r["id"], "chain") for r in g if r is not newest]
    con.executemany("INSERT OR IGNORE INTO links VALUES (?, ?, ?)", links)


def _by_time(events: list[tuple[int, dict[str, Any]]]) -> dict[int, int]:
    """Line number in the ledger -> the number the line has in the index. `events` are
    in the order of their times; the numbers go up with it, so that a query that sorts
    or compares lines goes by time. They differ only where git put a line of another
    computer below a later one."""
    lines: list[int] = [n for n, _ in events]
    return dict(zip(lines, sorted(lines)))


def _refill(con: sqlite3.Connection, repo: Path) -> None:
    """The full rebuild, inside the caller's write transaction."""
    led: ModuleType = _ledger()
    path: Path = _ledger_path(repo)
    with path.open("rb") as fh:
        mtime: int = os.fstat(fh.fileno()).st_mtime_ns
        raw: bytes = fh.read()
    raw = raw[: _whole(raw)]
    events: list[tuple[int, dict[str, Any]]] = led._parse(raw)
    if led.mended(repo, events):  # two entries had one number: read it again
        return _refill(con, repo)
    state: dict[str, Any] = led.fold(events)
    line: dict[int, int] = _by_time(events)
    events = [(line[n], ev) for n, ev in events]
    for x in state.values():
        x.lines = [line[n] for n in x.lines]
    for t in (*DERIVED, "meta"):
        con.execute(f"DELETE FROM {t}")
    with_fts: bool = _has_fts(con)
    if with_fts:
        try:
            con.execute("DELETE FROM fts")
        except sqlite3.OperationalError as e:
            if "fts5" not in str(e):
                raise
            with_fts = False  # the table is from a Python that had FTS5
    _write(con, enumerate(state.values(), 1), events, with_fts)
    _recount(con)
    _rechain(con)
    cutoff: datetime = datetime.now(timezone.utc) - timedelta(days=SHOWN_DAYS)
    con.execute(
        "DELETE FROM shown WHERE ts < ?", (cutoff.isoformat(timespec="seconds"),)
    )
    _set_meta(con, path, len(raw), mtime, raw.count(b"\n"), raw, with_fts)
    moved: dict[str, str] = {  # entry (start of its add's line key) -> its number
        entry: eid
        for _, ev in events if ev["ev"] == "renumber"
        for eid, entry in ev["on"].items()
    }
    if moved:
        con.execute("INSERT INTO meta VALUES ('moved', ?)", (json.dumps(moved),))


def _tail(con: sqlite3.Connection, path: Path, meta: dict[str, str]) -> str:
    """Fold only the ledger lines after the indexed bytes, inside the caller's
    write transaction: 'tail' when done, 'fresh' when no whole new line is
    there yet, '' when this index cannot be extended (the caller rebuilds).
    The fold is the kit's own, over a partial state: the entries the new
    lines name plus every stage (a claim line ends claims on other stages)."""
    try:
        size: int = int(meta["size"])
        base: int = int(meta["lines"])
        guard: str = meta["guard"]
    except (KeyError, ValueError):
        return ""
    if not _same_ledger(meta, path):
        return ""
    keep: int = min(GUARD_BYTES, size)
    with path.open("rb") as fh:
        mtime: int = os.fstat(fh.fileno()).st_mtime_ns
        fh.seek(size - keep)
        data: bytes = fh.read()
    head: bytes = data[:keep]
    if len(head) < keep or hashlib.sha256(head).hexdigest() != guard:
        return ""  # shrunk, or the indexed part was edited (a union merge)
    if len(data) == keep:
        return ""  # not grown, yet not fresh: touched or edited at equal length
    tail: bytes = data[keep:]
    tail = tail[: _whole(tail)]
    if not tail:
        return "fresh"
    led: ModuleType = _ledger()
    state: dict[str, Any] = {}
    rids: dict[str, int] = {}
    try:
        events: list[tuple[int, dict[str, Any]]] = led._parse(tail)
        line: dict[int, int] = _by_time(events)
        events = [(base + line[n], ev) for n, ev in events]
        moved: dict[str, str] = json.loads(meta.get("moved", "{}"))
        if any(
            ev.get("ev") == "renumber"  # it changes lines that are indexed
            or any(moved.get(k, x) != x for x, k in led._on(ev).items())
            for _, ev in events
        ):
            return ""  # a line means an entry by a number it no longer has
        last: float = max((  # the latest per zone: there text sorts as time does
            led._time({"ts": r[0]}) or 0.0
            for r in con.execute("SELECT max(ts) FROM events GROUP BY substr(ts, 20)")
        ), default=0.0)
        times: list[float | None] = [led._time(ev) for _, ev in events]
        if any(at is None or at < last for at in times):
            return ""  # a line that does not come after all indexed ones
        if last in times:  # of the same second: maybe an indexed line again
            with path.open("rb") as fh:
                known: bytes = fh.read(size)
            if any(x.strip() in known for x in tail.split(b"\n") if x.strip()):
                return ""
        named: list[str] = sorted({str(ev.get("id")) for _, ev in events})
        rows: list[sqlite3.Row] = con.execute(
            "SELECT rid, id, json FROM entries WHERE type = 'stage'"
        ).fetchall()
        for eid in named:
            rows += con.execute(
                "SELECT rid, id, json FROM entries WHERE id = ? AND type != 'stage'",
                (eid,),
            ).fetchall()
        for r in rows:
            state[r["id"]] = led.Entry(**json.loads(r["json"]))
            rids[r["id"]] = r["rid"]
        led.fold(events, state)
    except (led.LedgerError, TypeError, ValueError):
        return ""  # the rebuild raises the ledger's error with its real line
    with_fts: bool = meta.get("fts") == "1"
    old: list[tuple[int]] = [(rid,) for rid in rids.values()]
    if with_fts:
        try:
            con.executemany("DELETE FROM fts WHERE rowid = ?", old)
        except sqlite3.OperationalError as e:
            if "fts5" not in str(e):
                raise
            return ""
    recount: set[str] = set(state)  # their rows are rewritten with cited 0
    for eid in rids:  # and what they linked to before may lose a citation
        recount.update(
            r["dst"]
            for r in con.execute("SELECT dst FROM links WHERE src = ?", (eid,))
        )
    con.executemany("DELETE FROM links WHERE src = ?", [(eid,) for eid in rids])
    con.executemany("DELETE FROM files WHERE id = ?", [(eid,) for eid in rids])
    top: int = con.execute("SELECT coalesce(max(rid), 0) FROM entries").fetchone()[0]
    for eid in state:
        if eid not in rids:  # new entries follow in fold order, as in a rebuild
            top += 1
            rids[eid] = top
    recount |= _write(
        con, [(rids[eid], e) for eid, e in state.items()], events, with_fts
    )
    _recount(con, sorted(recount))
    _rechain(con)
    _set_meta(
        con, path, size + len(tail), mtime, base + tail.count(b"\n"), head + tail,
        with_fts,
    )
    return "tail"


def backend(con: sqlite3.Connection) -> str:
    """'fts5' when the index has a filled full-text table and $RK_INDEX_FTS is
    not '0'; else 'scan'."""
    if os.environ.get(FTS_ENV, "").strip() == "0":
        return "scan"
    row: sqlite3.Row | None = con.execute(
        "SELECT value FROM meta WHERE key = 'fts'"
    ).fetchone()
    return "fts5" if row is not None and row["value"] == "1" else "scan"


def entry(con: sqlite3.Connection, eid: str) -> dict[str, object] | None:
    """The stored fold state of one entry (dataclasses.asdict of the kit's
    Entry, its `lines` as the index numbers them, `_by_time`), or None."""
    row: sqlite3.Row | None = con.execute(
        "SELECT json FROM entries WHERE id = ?", (eid,)
    ).fetchone()
    return None if row is None else json.loads(row["json"])


# ---- ranked search (design 3.3) ----------------------------------------------

STOP: frozenset[str] = frozenset(
    "the and for are but not you all any can had her his was one our out has have "
    "with this that from they will would there their what about which when how "
    "into than then them these those some could other its also should please does "
    "did why where who whom been were just only over very each such per via".split()
)
_WORD_RE: re.Pattern[str] = re.compile(r"[^\W_]+")
_ID_RE: re.Pattern[str] = re.compile(r"\b[A-Z]{1,3}-[1-9][0-9]*\b")
_SPLIT_RE: re.Pattern[str] = re.compile(r"[\s,;()\[\]{}<>\"'`]+")
PATH_LOOKUPS: int = 50  # path-like tokens of one text looked up in `files`
_COLS: str = (
    "rid, id, type, title, status, owner, stage, label, updated, pin, inforce, cited"
)


def _snapshot(fn: Callable[..., _T]) -> Callable[..., _T]:
    """Run `fn(con, ...)` in one read transaction: its queries see one state
    of the index while another session rebuilds it."""

    @functools.wraps(fn)
    def run(con: sqlite3.Connection, *args: object, **kwargs: object) -> _T:
        if con.in_transaction:
            return fn(con, *args, **kwargs)
        con.execute("BEGIN")
        try:
            return fn(con, *args, **kwargs)
        finally:
            con.execute("ROLLBACK")

    return run


def terms(text: str) -> list[str]:
    """The query terms of `text`: lowercase runs of TERM_MIN or more letters
    and digits, minus the stop list, the first TERMS_MAX distinct."""
    out: list[str] = []
    for w in _WORD_RE.findall(text.lower()):
        if len(w) >= TERM_MIN and w not in STOP and w not in out:
            out.append(w)
            if len(out) == TERMS_MAX:
                break
    return out


def _stem(w: str) -> str:
    # ponytail: crude suffix stemmer for the scan backend (plural, -ing, -ed,
    # final e); FTS5's porter is the real one, a few thousand entries the ceiling
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and w[-2] not in "sui":
        w = w[:-1]
    for suffix in ("ing", "ed"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: -len(suffix)]
            if w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            break
    return w[:-1] if len(w) > 3 and w.endswith("e") else w


def _sets_fts(
    con: sqlite3.Connection, ts: list[str]
) -> dict[str, tuple[set[int], set[int]]]:
    """Per term: (rids matching anywhere, rids matching in title or label)."""
    out: dict[str, tuple[set[int], set[int]]] = {}
    q: str = "SELECT rowid FROM fts WHERE fts MATCH ?"
    for t in ts:
        anywhere: set[int] = {r[0] for r in con.execute(q, (f'"{t}"',))}
        head: set[int] = (
            {r[0] for r in con.execute(q, (f'{{title label}}: "{t}"',))}
            if anywhere else set()
        )
        out[t] = (anywhere, head)
    return out


def _sets_scan(
    con: sqlite3.Connection, ts: list[str]
) -> dict[str, tuple[set[int], set[int]]]:
    # ponytail: linear scan of every entry per query; upgrade = FTS5
    stems: dict[str, str] = {t: _stem(t) for t in ts}
    out: dict[str, tuple[set[int], set[int]]] = {t: (set(), set()) for t in ts}
    for r in con.execute("SELECT rid, title, label, json FROM entries"):
        d: dict[str, Any] = json.loads(r["json"])
        head: set[str] = {
            _stem(w) for w in _WORD_RE.findall(f"{r['title']} {r['label']}".lower())
        }
        text: str = f"{d['desc']} {_note_text(d)}".lower()
        body: set[str] = {_stem(w) for w in _WORD_RE.findall(text)}
        for t, s in stems.items():
            if s in head:
                out[t][1].add(r["rid"])
            if s in head or s in body:
                out[t][0].add(r["rid"])
    return out


def held(con: sqlite3.Connection, term: str) -> int:
    """How many entries hold one term of `terms` anywhere, events left out (D-641)."""
    sets: dict[str, tuple[set[int], set[int]]] = (
        _sets_fts(con, [term]) if backend(con) == "fts5" else _sets_scan(con, [term])
    )
    events: set[int] = {
        r["rid"] for r in con.execute("SELECT rid FROM entries WHERE type = 'event'")
    }
    return len(sets[term][0] - events)


def _mentions(
    con: sqlite3.Connection, text: str, rows: dict[int, sqlite3.Row]
) -> tuple[dict[int, list[str]], str]:
    """Exact mentions in `text`: ids, labels and paths the index knows, as
    {rid: ["=<mention>", ...]}, and the text without them."""
    by_id: dict[str, int] = {r["id"]: rid for rid, r in rows.items()}
    by_label: dict[str, int] = {
        r["label"]: rid for rid, r in rows.items() if r["label"]
    }
    found: dict[int, list[str]] = {}
    rest: str = text
    lookups: int = 0
    for tok in dict.fromkeys(_ID_RE.findall(text) + _SPLIT_RE.split(text)):
        tok = tok.rstrip(".:!?")
        rids: list[int] = []
        name: str = tok
        if tok in by_id:
            rids = [by_id[tok]]
        elif tok in by_label:
            rids = [by_label[tok]]
        elif ("/" in tok or "." in tok) and lookups < PATH_LOOKUPS:
            lookups += 1
            for name in _names(tok):
                rids = [
                    by_id[r["id"]]
                    for r in con.execute(
                        "SELECT DISTINCT id FROM files WHERE path = ? ORDER BY id",
                        (name,),
                    )
                    if r["id"] in by_id
                ]
                if rids:
                    break
        for rid in rids:
            if MENTION + name not in found.setdefault(rid, []):
                found[rid].append(MENTION + name)
        if rids:
            rest = rest.replace(tok, " ")
    return found, rest


def _hit(
    r: sqlite3.Row, rel: float, matched: Iterable[str], ctx_stage: str,
    why: str = "", head: Iterable[str] = (),
) -> Hit:
    weight: float = (
        1.0 + W_PIN * bool(r["pin"])
        + W_STAGE * bool(ctx_stage and r["stage"] == ctx_stage)
        + W_INFORCE * bool(r["inforce"]) + W_CITED * min(r["cited"], CITED_CAP)
    )
    return Hit(
        r["id"], r["type"], r["status"], r["owner"], r["stage"], r["title"],
        bool(r["pin"]), bool(r["inforce"]), rel, rel * weight, tuple(matched),
        why, tuple(head),
    )


def _ordered(hits: list[Hit], rows: dict[str, sqlite3.Row]) -> list[Hit]:
    """score descending, then updated descending, then id."""
    # ponytail: `updated` compared as text; exact across time zones needs a parse
    hits = sorted(hits, key=lambda h: h.id)
    hits.sort(key=lambda h: str(rows[h.id]["updated"]), reverse=True)
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits


def docs(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(id, title and desc) per entry in rid order: the one text a semantic
    provider embeds and scores (vectors.py stores its sha1)."""
    return [
        (r["id"], f"{r['title']} {json.loads(r['json']).get('desc', '')}".strip())
        for r in con.execute("SELECT id, title, json FROM entries ORDER BY rid")
    ]


def _fuse(
    con: sqlite3.Connection, text: str, hits: list[Hit], cand: dict[str, sqlite3.Row],
    ctx_stage: str, semantic: SemanticProvider,
) -> list[Hit]:
    """D-318: hits with an exact mention first, in lexical order; the rest by
    reciprocal-rank fusion (RRF_K, equal weights) of the lexical ranking
    without the stage weight and the candidates the provider scores, by
    cosine; ties keep word, then vector order. score = the fused value (a
    mention: the top one), rel and terms stay lexical. `hits` unchanged when
    the provider scores no candidate."""
    ranked: list[tuple[str, float]] = sorted(
        (x for x in semantic(text, [d for d in docs(con) if d[0] in cand])
         if x[0] in cand),
        key=lambda x: -x[1],
    )
    if not ranked:
        return hits
    words: list[str] = [  # the stage only weighs the lexical answer (D-318)
        h.id for h in _ordered(
            [_hit(cand[h.id], h.rel, h.terms, "", h.why, h.head) for h in hits], cand
        )
    ]
    vectors: list[str] = [eid for eid, _ in ranked]
    fused: dict[str, float] = {}
    for ids in (words, vectors):
        for k, eid in enumerate(ids, 1):
            fused[eid] = fused.get(eid, 0.0) + 1.0 / (RRF_K + k)
    place: dict[str, int] = {eid: n for n, eid in enumerate(fused)}
    said: list[str] = [
        h.id for h in hits if any(t.startswith(MENTION) for t in h.terms)
    ]
    rest: list[str] = sorted(
        (eid for eid in fused if eid not in said), key=lambda e: (-fused[e], place[e])
    )
    top: float = max(fused.values())
    word_at: dict[str, int] = {eid: k for k, eid in enumerate(words, 1)}
    vector_at: dict[str, int] = {eid: k for k, eid in enumerate(vectors, 1)}
    cos: dict[str, float] = dict(ranked)
    by_id: dict[str, Hit] = {h.id: h for h in hits}
    return [
        replace(
            by_id[eid] if eid in by_id else _hit(cand[eid], 0.0, (), ctx_stage),
            score=top if eid in said else fused[eid], word=word_at.get(eid, 0),
            meaning=vector_at.get(eid, 0), cos=cos.get(eid),
        )
        for eid in said + rest
    ]


@_snapshot
def search(
    con: sqlite3.Connection, text: str, *, types: tuple[str, ...] = (),
    inforce: bool = False, stage: str = "", ctx_stage: str = "", limit: int = 20,
    semantic: SemanticProvider | None = None, events: bool = False,
) -> list[Hit]:
    """Entries ranked for `text` by the one formula of design 3.3, on either
    backend. `types`, `inforce` and `stage` filter; `ctx_stage` only weighs.
    An exact mention (id, label, a path in `files`) gives rel 1 and leads
    Hit.terms with the MENTION prefix; the matched query terms follow, and
    Hit.head holds those of them that matched in the title or label. Entries of
    type event (D-641) are as good as absent, also for the weight of a term,
    without `events` or "event" in `types`."""
    rows: dict[int, sqlite3.Row] = {
        r["rid"]: r for r in con.execute(f"SELECT {_COLS} FROM entries")
        if events or r["type"] != "event" or "event" in types
    }
    mentions, rest = _mentions(con, text, rows)
    ts: list[str] = terms(rest)
    sets: dict[str, tuple[set[int], set[int]]] = {
        t: (anywhere & rows.keys(), head & rows.keys())
        for t, (anywhere, head) in (
            _sets_fts(con, ts) if backend(con) == "fts5" else _sets_scan(con, ts)
        ).items()
    } if ts else {}
    idf: dict[str, float] = {
        t: math.log(1.0 + len(rows) / len(sets[t][0])) for t in ts if sets[t][0]
    }
    kept: set[str] = set(sorted(idf, key=lambda t: -idf[t])[:TERMS_KEPT])
    # a word no entry holds is part of the question too: as heavy as one that a
    # single entry holds, so matching only the everyday words is a weak match
    lost: float = math.log(1.0 + len(rows)) * (len(ts) - len(idf))
    total: float = sum(idf[t] for t in kept) + lost
    acc: dict[int, float] = {}
    matched: dict[int, list[str]] = {rid: list(m) for rid, m in mentions.items()}
    heads: dict[int, list[str]] = {}
    for t in ts:  # query order, so Hit.terms reads like the query
        if t not in kept:
            continue
        for rid in sets[t][0]:
            in_head: bool = rid in sets[t][1]
            acc[rid] = acc.get(rid, 0.0) + idf[t] * (1.0 if in_head else BODY)
            matched.setdefault(rid, []).append(t)
            if in_head:
                heads.setdefault(rid, []).append(t)
    cand: dict[str, sqlite3.Row] = {
        r["id"]: r
        for r in rows.values()
        if (not types or r["type"] in types)
        and (not inforce or r["inforce"])
        and (not stage or r["stage"] == stage)
    }
    hits: list[Hit] = _ordered(
        [
            _hit(
                rows[rid],
                1.0 if rid in mentions else min(1.0, acc[rid] / total),
                found, ctx_stage, head=heads.get(rid, ()),
            )
            for rid, found in matched.items()
            if rows[rid]["id"] in cand
        ],
        cand,
    )
    if semantic is not None:
        try:
            hits = _fuse(con, text, hits, cand, ctx_stage, semantic)
        except Exception:  # a provider's trouble never costs the lexical answer
            pass
    return hits[: max(limit, 0)]


# ---- file, related and session lookups ---------------------------------------


def _by_id(con: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    return {r["id"]: r for r in con.execute(f"SELECT {_COLS} FROM entries")}


def _file_key(con: sqlite3.Connection, path: str) -> str:
    """The path in `files` that `path` means: itself (normalised); for an
    absolute path the one relative to the ledger's repo, else its longest
    suffix of two or more parts that `files` knows (the same file in a
    worktree or another checkout). '' when the index knows none."""
    tries: list[str] = []
    for p in _names(path):
        if not (p.startswith("/") or re.match(r"[A-Za-z]:/", p)):
            tries.append(p)
            continue
        row: sqlite3.Row | None = con.execute(
            "SELECT value FROM meta WHERE key = 'ledger_path'"
        ).fetchone()
        root: str = Path(row["value"]).parents[1].as_posix() if row else ""
        parts: list[str] = [x for x in p.split("/") if x]
        if root and p.startswith(root + "/"):
            tries.append(p[len(root) + 1:])
        tries += ["/".join(parts[k:]) for k in range(len(parts) - 1)]
    for t in tries:
        if t and con.execute(
            "SELECT 1 FROM files WHERE path = ? LIMIT 1", (t,)
        ).fetchone():
            return t
    return ""


@_snapshot
def about_file(
    con: sqlite3.Connection, path: str, *, inforce: bool = True
) -> list[Hit]:
    """Entries naming `path` (a changed file, its old name, a ref: rel 1,
    Hit.why "ref") plus the decisions linked to or from them, one hop (rel
    BODY, Hit.why "via <ID>"). `inforce`: only decisions in force."""
    key: str = _file_key(con, path)
    if not key:
        return []
    rows: dict[str, sqlite3.Row] = _by_id(con)
    direct: list[str] = [
        r["id"]
        for r in con.execute(
            "SELECT DISTINCT id FROM files WHERE path = ? ORDER BY id", (key,)
        )
        if r["id"] in rows
    ]
    found: dict[str, tuple[float, str]] = {d: (1.0, "ref") for d in direct}
    for d in direct:
        for r in con.execute(
            f"SELECT dst AS x FROM links WHERE src = ? AND kind IN {CITING} UNION "
            f"SELECT src FROM links WHERE dst = ? AND kind IN {CITING} ORDER BY 1",
            (d, d),
        ):
            x: str = r["x"]
            if x in rows and x not in found and rows[x]["type"] == "decision":
                found[x] = (BODY, VIA + d)
    return _ordered(
        [
            _hit(rows[i], rel, (MENTION + key,), "", why)
            for i, (rel, why) in found.items()
            if not inforce or rows[i]["inforce"]
        ],
        rows,
    )


def suspects(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """Replaced in so many words: (decision still in force, newer decision in
    force that says it replaces it) pairs, the oldest first. These are the
    `says-replaces` links (kept for every such claim in a decision's title,
    note or desc) whose two ends are in force. Reported, never resolved
    here: the fix is `rk supersede`."""
    return [
        (r["dst"], r["src"])
        for r in con.execute(
            "SELECT l.dst, l.src FROM links l JOIN entries o ON o.id = l.dst "
            "JOIN entries n ON n.id = l.src WHERE l.kind = 'says-replaces' "
            "AND o.inforce = 1 AND n.inforce = 1 AND n.rid > o.rid "
            "ORDER BY o.rid, n.rid"
        )
    ]


def chains(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """Same subject, said again: (older decision in force, the newest decision
    in force whose title starts with the same words) pairs, the oldest first
    (the `chain` links). A hint to look, weaker than suspects(): two rulings
    on one subject can both hold."""
    return [
        (r["dst"], r["src"])
        for r in con.execute(
            "SELECT l.dst, l.src FROM links l JOIN entries o ON o.id = l.dst "
            "WHERE l.kind = 'chain' ORDER BY o.rid"
        )
    ]


def session_events(
    con: sqlite3.Connection, sid: str, limit: int = 5
) -> list[sqlite3.Row]:
    """The newest `limit` ledger lines of session `sid`, newest first: the
    columns of `events` plus the entry's `title` and `type`."""
    if not sid:
        return []
    return con.execute(
        "SELECT e.line, e.ts, e.who, e.ev, e.id, e.sid, e.status, e.keys, "
        "n.title, n.type FROM events e LEFT JOIN entries n ON n.id = e.id "
        "WHERE e.sid = ? ORDER BY e.line DESC LIMIT ?", (sid, max(limit, 0)),
    ).fetchall()


def claimed_stage(con: sqlite3.Connection, sid: str) -> str:
    """The open stage session `sid` claims (S-n), or ''."""
    if not sid:
        return ""
    for r in con.execute(
        "SELECT id, json FROM entries WHERE type = 'stage' AND status = 'open' "
        "ORDER BY rid"
    ):
        if json.loads(r["json"]).get("claim") == sid:
            return str(r["id"])
    return ""


# ---- shown: what a session was already told (not derived) --------------------
# keys: 'e:<ID>' entry put in context, 'f:<path>' file handled, 'focus'.
# Index trouble never raises here: an unreadable table reads as nothing shown,
# a write that loses the lock race is dropped (the pointer may come once more).


def shown(con: sqlite3.Connection, sid: str, keys: list[str]) -> set[str]:
    """Those of `keys` already shown to session `sid`."""
    if not keys:
        return set()
    marks: str = ", ".join("?" * len(keys))
    try:
        return {
            r["key"]
            for r in con.execute(
                f"SELECT key FROM shown WHERE sid = ? AND key IN ({marks})",
                (sid, *keys),
            )
        }
    except sqlite3.Error:
        return set()


def mark_shown(con: sqlite3.Connection, sid: str, keys: list[str]) -> None:
    now: str = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        con.executemany(
            "INSERT OR REPLACE INTO shown VALUES (?, ?, ?)",
            [(sid, k, now) for k in keys],
        )
    except sqlite3.Error:
        pass


def forget_shown(con: sqlite3.Connection, sid: str) -> None:
    """Drop the session's rows (after a compaction its context is gone)."""
    try:
        con.execute("DELETE FROM shown WHERE sid = ?", (sid,))
    except sqlite3.Error:
        pass
