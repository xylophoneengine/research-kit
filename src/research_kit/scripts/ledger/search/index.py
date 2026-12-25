"""Derived SQLite index of pm/ledger.jsonl for research-kit: folded entries,
one row per ledger line, link and file tables, a full-text table when this
Python's SQLite has FTS5, the per-session `shown` table, and the `vectors`
table of vectors.py (kept like `shown`). query.py asks it.

The ledger stays the only source of truth: the index lives next to it in
`pm/.index/` (`index_dir`; the folder ignores itself for git; $RK_INDEX_DIR
moves it elsewhere) and can be deleted at any time. `sync` compares the ledger's size
with the size the index was built from: equal means fresh (one stat, the
ledger is not read); a grown ledger whose indexed part is untouched gets only
its new lines folded; anything else is a full rebuild. The fold is the kit's
own: the ledger's modules are loaded lazily and only to fold. A last line still being
written (no newline, not yet JSON) waits for the next sync. Standard library
only.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import posixpath
import re
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple, cast

from research_kit.scripts.ledger import core, entry_ops, search

# 2: entries.milestone, entries.cited, link kind says-replaces
# 3: no says-replaces link for a denied wording ("does not replace D-1"): same
#    tables, other rows, so an index of 2 is rebuilt
# 4: a denial anywhere in the clause, "no longer" and "was D-n" only in their
#    explicit forms (DB-138): other rows again
# 5: "instead of / rather than replacing", e.g., questions, conditions and
#    quoted wording are no claim (entry_ops.decisions.says_replaces, DB-139..DB-143)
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
# 15: entries.uid, prefix, num and born; links of the kinds fixes and superseded_by;
#     `guard` is about all indexed bytes. In a file of its own, INDEX_FILE: rk 0.3.9
#     drops the tables of every other version in its index.sqlite
# 16: the tables of weekly files (WEEKLY); fts keeps the words and not the texts
# It goes up with each field that core.model.Entry gets or loses too: entries.json holds
# them all, and two states of rk with one version number would read each other's rows.
# So it does with any change of what the rows say: over weekly files another version of
# rk is no reason to build anew (R21).
SCHEMA: int = 16
LEDGER_REL: str = "pm/ledger.jsonl"
INDEX_FILE: str = "ledger-2.sqlite"
DIR_ENV: str = "RK_INDEX_DIR"
LOCAL_DIR: str = ".index"  # next to the ledger when $RK_INDEX_DIR is unset
MEND_FILE: str = "mend.lock"  # empty; locked by who deletes a damaged index
IGNORE_FILE: str = ".gitignore"
FTS_ENV: str = "RK_INDEX_FTS"  # "0" forces the scan backend
SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[3] / "VERSION"
LOCK_TIMEOUT_S: float = 0.25  # wait for another session's sync, then go stale
WAIT_MAX_S: float = 10.0  # so long a write waits for it, then it reads all lines itself
SHOWN_DAYS: int = 30  # `shown` rows older than this go on a full rebuild
MAX_NUM: int = 2**63 - 1  # the highest number a column holds
WEEKLY: tuple[str, ...] = (  # empty for a ledger in one file (search/partsindex.py)
    "parts", "places", "lines", "bad", "moves", "names", "orphans"
)
DERIVED: tuple[str, ...] = ("entries", "events", "links", "files", *WEEKLY)
TRIES: int = 5  # how often a weekly file may change while it is read
# replaced only in words (reported by suspects() and chains(), never changed);
# the wording itself: entry_ops.decisions.says_replaces
CHAIN_WORDS: int = 4  # same subject: titles share this many leading words
CHAIN_CHARS: int = 25  # and that shared start is at least this long

_DDL: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS entries("
    "rid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, "
    "title TEXT NOT NULL, status TEXT NOT NULL, owner TEXT NOT NULL, "
    "stage TEXT NOT NULL, label TEXT NOT NULL, created TEXT NOT NULL, "
    "updated TEXT NOT NULL, pin INTEGER NOT NULL, inforce INTEGER NOT NULL, "
    "milestone TEXT NOT NULL, cited INTEGER NOT NULL, "
    "first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, json TEXT NOT NULL, "
    # the fixed id (core.book.uids), the two parts of `id`, and `created` in seconds
    "uid TEXT NOT NULL UNIQUE, prefix TEXT NOT NULL, num INTEGER NOT NULL, "
    "born REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS entries_type ON entries(type, status)",
    "CREATE INDEX IF NOT EXISTS entries_status ON entries(status, type)",
    "CREATE INDEX IF NOT EXISTS entries_num ON entries(prefix, num)",
    "CREATE INDEX IF NOT EXISTS entries_label ON entries(label)",
    "CREATE INDEX IF NOT EXISTS entries_force ON entries(first_line) "
    "WHERE inforce = 1",
    "CREATE INDEX IF NOT EXISTS entries_pin ON entries(pin) WHERE pin = 1",
    "CREATE INDEX IF NOT EXISTS entries_stage ON entries(stage, status)",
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
    # a file below pm/ledger/: its name there; of its bytes the first `indexed` are in
    # the index, their hash is `guard`, and they are `lines` lines; `why`: what is wrong
    # with its first line; `counts` is 0 when its lines are left out for that
    "CREATE TABLE IF NOT EXISTS parts(part INTEGER PRIMARY KEY, "
    "name TEXT NOT NULL UNIQUE, size INTEGER NOT NULL, mtime INTEGER NOT NULL, "
    "indexed INTEGER NOT NULL, guard BLOB NOT NULL, lines INTEGER NOT NULL, "
    "why TEXT NOT NULL, counts INTEGER NOT NULL)",
    # every place where a line stands; `hash` is made of its bytes and names it
    "CREATE TABLE IF NOT EXISTS places(part INTEGER NOT NULL, no INTEGER NOT NULL, "
    "off INTEGER NOT NULL, len INTEGER NOT NULL, hash INTEGER NOT NULL, "
    "PRIMARY KEY(part, no)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS places_hash ON places(hash)",
    # each line once, under the number that `events` and `entries` give it
    "CREATE TABLE IF NOT EXISTS lines(line INTEGER PRIMARY KEY, "
    "hash INTEGER NOT NULL UNIQUE, uid TEXT NOT NULL, at REAL NOT NULL)",
    "CREATE INDEX IF NOT EXISTS lines_uid ON lines(uid, line)",
    # what is wrong with a line, and the numbers in one that cannot be read
    "CREATE TABLE IF NOT EXISTS bad(part INTEGER NOT NULL, no INTEGER NOT NULL, "
    "why TEXT NOT NULL, ids TEXT NOT NULL)",
    # the renumber lines; `key` settles which of two in one second is the first
    "CREATE TABLE IF NOT EXISTS moves(hash INTEGER PRIMARY KEY, uid TEXT NOT NULL, "
    "old TEXT NOT NULL, new TEXT NOT NULL, ts TEXT NOT NULL, at REAL NOT NULL, "
    "key TEXT NOT NULL)",
    # which other entries the lines of an entry name
    "CREATE TABLE IF NOT EXISTS names(src TEXT NOT NULL, dst TEXT NOT NULL, "
    "PRIMARY KEY(src, dst)) WITHOUT ROWID",
    "CREATE INDEX IF NOT EXISTS names_dst ON names(dst)",
    # entries that have lines but no add, and the number those lines use
    "CREATE TABLE IF NOT EXISTS orphans(uid TEXT PRIMARY KEY, id TEXT NOT NULL)",
    # lines that stood in a file and are in none now; kept like shown
    "CREATE TABLE IF NOT EXISTS gone(hash INTEGER PRIMARY KEY, part TEXT NOT NULL, "
    "id TEXT NOT NULL)",
)
_FTS_DDL: str = (  # without the texts, which entries.json holds
    "CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5("
    "title, label, desc, note, tokenize = 'porter unicode61', content = '')"
)
# an anchor stands in the last part of a path; a folder may have a # in its name
_REF_TAIL_RE: re.Pattern[str] = re.compile(r"(#[^/]*|:\d+(-\d+)?)$")
_NON_PATH_RE: re.Pattern[str] = re.compile(r"^(doi|arxiv):", re.I)
# after a shared title start: a number or a commit hash marks one-off records
_ONE_OFF_RE: re.Pattern[str] = re.compile(r"\d+|(?=[0-9a-f]*\d)[0-9a-f]{7,40}")
CITING: str = "('link', 'supersedes')"  # link kinds that count for `cited`
WORD_RE: re.Pattern[str] = re.compile(r"[^\W_]+")

# ---- location, schema, open ---------------------------------------------------------


# the ledger's modules are imported where they are used, on a rebuild only: a read needs
# none of them


@functools.cache
def _kit() -> str:
    """The kit version (VERSION), read without loading the ledger ('unknown' if not)."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def _ledger_path(repo: Path) -> Path:
    """The ledger of `repo`, links followed: one ledger, one path."""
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


def instant(ts: str) -> float:
    """The time `ts` in seconds, so that times from two time zones compare; a day, or a
    time without a zone, is local, and what is no time comes before all others."""
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _connect(target: str) -> sqlite3.Connection:
    """A connection that begins no transaction by itself and gives rows by name; its
    queries sort times with instant(), the function above."""
    con: sqlite3.Connection = sqlite3.connect(
        target, timeout=LOCK_TIMEOUT_S, isolation_level=None
    )
    con.row_factory = sqlite3.Row
    con.create_function("instant", 1, instant)
    return con


def _has_fts(con: sqlite3.Connection) -> bool:
    """The index has the full-text table; this Python may still be unable to use it."""
    found: sqlite3.Row | None = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fts'"
    ).fetchone()
    return found is not None


def _schema(con: sqlite3.Connection) -> None:
    """Create the tables (derived ones afresh when the stored schema is another
    version); `shown` and `vectors` are never dropped."""
    have: int = con.execute("PRAGMA user_version").fetchone()[0]
    if have == SCHEMA:
        return
    con.execute("BEGIN IMMEDIATE")
    with con:  # commits, or rolls back when it raises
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


def _made_dir(repo: Path) -> Path:
    """`index_dir`, made when it is not there yet."""
    folder: Path = index_dir(repo)
    local: bool = not os.environ.get(DIR_ENV, "").strip()
    # in the project: pm/ is there already (the ledger is in it), never made here
    folder.mkdir(mode=0o700, parents=not local, exist_ok=True)
    ignore: Path = folder / IGNORE_FILE
    if local and not ignore.exists():
        ignore.write_bytes(b"*\n")  # git sees nothing in here, this file included
    return folder


def _open_sound(path: Path) -> sqlite3.Connection | None:
    """The connection to the index file `path`, checked, schema in place; None when
    another session has put a new file there meanwhile. sqlite3.DatabaseError when it
    is damaged."""
    was: os.stat_result | None = path.stat() if path.exists() else None
    con: sqlite3.Connection = _connect(str(path))
    try:
        try:
            con.execute("PRAGMA journal_mode = WAL")  # readers never block
            # not OFF: after a power cut the file may lack its last changes, but never
            # hold half of one, which would look up to date and show old entries
            con.execute("PRAGMA synchronous = NORMAL")
        except sqlite3.OperationalError:
            pass  # locked or read-only: the default journal works too
        _check(con)
        if was and not os.path.samestat(was, path.stat()):
            # another session has built it anew: this is the deleted file, sound
            # only as long as the -wal file of the new one covers it
            con.close()
            return None
        _schema(con)
    except BaseException:
        con.close()
        raise
    return con


def open_file(repo: Path) -> sqlite3.Connection:
    """The index file's connection, checked, schema in place. sqlite3.Error or OSError
    when it cannot be had. A damaged file is deleted and made anew, once: it holds
    nothing that the ledger does not."""
    path: Path = _made_dir(repo) / INDEX_FILE
    for attempt in (0, 1):
        try:
            con: sqlite3.Connection | None = _open_sound(path)
        except sqlite3.OperationalError:  # locked, read-only: not damaged
            raise
        except sqlite3.DatabaseError:
            if attempt or not _delete_damaged(repo):
                raise
            continue
        if con is not None:
            return con
    raise sqlite3.DatabaseError("another session replaces the index file")


def _delete_damaged(repo: Path) -> bool:
    """Deletes the index file if it is still damaged: another session may have built it
    anew since this one looked. False while another one is at it here."""
    path: Path = index_dir(repo) / INDEX_FILE
    with path.with_name(MEND_FILE).open("ab+") as fh:  # closing it frees the lock
        if not core.store.try_lock(fh):
            return False
        if damaged(repo):
            for tail in ("", "-wal", "-shm"):
                Path(str(path) + tail).unlink(missing_ok=True)
    return True


def _memory(repo: Path, held: bool = False) -> sqlite3.Connection:
    """An index of `repo` that dies with the process, for when no file can be had.
    `held` as in `_sync`."""
    con: sqlite3.Connection = _connect(":memory:")
    _schema(con)
    _sync(con, repo, held)
    return con


def is_memory(con: sqlite3.Connection) -> bool:
    """True for the in-memory fallback: `shown` does not outlive the process."""
    return not con.execute("PRAGMA database_list").fetchone()[2]


def open_index(repo: Path, sync: bool = True) -> sqlite3.Connection:
    """The index of `repo`'s ledger, synced unless told not to. Never raises
    for index trouble (no writable dir, a locked or broken file): it falls
    back to an in-memory index. Raises core.model.LedgerError only when the ledger
    itself does not fold. Row factory sqlite3.Row."""
    try:
        con: sqlite3.Connection = open_file(repo)
        try:
            if not sync or _sync(con, repo) != "stale" or _same_ledger(
                _meta(con), _ledger_path(repo)
            ):
                return con
        except BaseException:
            con.close()
            raise
        con.close()  # locked before its first build, or with another version's rows
    except (sqlite3.Error, OSError):
        pass
    return _memory(repo)


def up_to_date(repo: Path) -> sqlite3.Connection | None:
    """The index file of `repo`, synced, when it holds every byte of the ledger; what is
    read from it stays as it is at this moment, whatever others write. None when it does
    not: no file can be had, another session writes it, or the ledger is refused or ends
    in half a line."""
    try:
        con: sqlite3.Connection = open_file(repo)
    except (sqlite3.Error, OSError):
        return None
    good: bool = False
    try:
        _sync(con, repo)
        con.execute("BEGIN")  # the first read after it fixes the rows
        good = _fresh(con, repo)
    except (sqlite3.Error, OSError, core.model.LedgerError):
        pass
    finally:
        if not good:
            con.close()
    return con if good else None


def exact(repo: Path) -> sqlite3.Connection:
    """As `up_to_date`, else an index in memory of the ledger as it is at this moment.
    LedgerError when the ledger is refused."""
    return up_to_date(repo) or _memory(repo)


def is_built(repo: Path, project: str) -> bool:
    """The index file holds the weekly ledger `project` of `repo`, if perhaps not its
    newest lines. Builds nothing."""
    try:
        con: sqlite3.Connection = open_file(repo)
    except (sqlite3.Error, OSError):
        return False
    try:
        meta: dict[str, str] = _meta(con)
    finally:
        con.close()
    return meta.get("project") == project and _same_ledger(meta, _ledger_path(repo))


def awaited(repo: Path) -> sqlite3.Connection:
    """As `exact`, for who holds the lock of a weekly ledger and is about to write: a
    session that has the index is waited for, WAIT_MAX_S at most, since a new number
    comes out of it. `partsindex.Doubles` when a number is used twice: the caller
    repairs that."""
    until: float = time.monotonic() + WAIT_MAX_S
    while time.monotonic() < until:
        try:
            con: sqlite3.Connection = open_file(repo)
        except (sqlite3.Error, OSError) as e:
            if _is_busy(e):
                continue
            break
        good: bool = False
        try:
            _sync(con, repo, held=True)
            con.execute("BEGIN")  # the first read after it fixes the rows
            good = _fresh(con, repo)
        except sqlite3.Error as e:
            if not _is_busy(e):
                break
        finally:
            if not good:
                con.close()
        if good:
            return con
    return _memory(repo, held=True)


# ---- sync ---------------------------------------------------------------------------


def _meta(con: sqlite3.Connection) -> dict[str, str]:
    """What the index says about itself: which bytes of which ledger it holds."""
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}


def of_weeks(meta: dict[str, str]) -> bool:
    """The index was filled from weekly files."""
    return "project" in meta


def weekly(con: sqlite3.Connection) -> bool:
    """The index was filled from weekly files (`of_weeks`)."""
    return of_weeks(_meta(con))


def _same_ledger(meta: dict[str, str], path: Path) -> bool:
    """The index was built from this ledger, one in one file by this kit version. Two
    versions side by side build that anew at each switch (0.3 s for 3,000 entries): that
    costs less than an answer from the rows of a version that read the ledger otherwise.
    Over weekly files SCHEMA alone says it."""
    return meta.get("ledger_path") == str(path) and (
        of_weeks(meta) or meta.get("kit") == _kit()
    )


def _fresh(con: sqlite3.Connection, repo: Path) -> bool:
    """Same size and same mtime as when it was indexed (a hand fix that keeps
    the length still moves the mtime), of every weekly file too."""
    meta: dict[str, str] = _meta(con)
    path: Path = _ledger_path(repo)
    st: os.stat_result = os.stat(path)
    return (
        _same_ledger(meta, path)
        and meta.get("size") == str(st.st_size)
        and meta.get("mtime") == str(st.st_mtime_ns)
        and (not of_weeks(meta) or search.partsindex.unchanged(con, repo))
    )


def _begin(con: sqlite3.Connection) -> bool:
    """Take the write lock; False when another session holds it too long."""
    try:
        con.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as e:
        if _is_busy(e):
            return False
        raise
    return True


def _is_busy(err: Exception) -> bool:
    """SQLite says that another session holds the index."""
    return isinstance(err, sqlite3.OperationalError) and (
        "locked" in str(err) or "busy" in str(err)
    )


def _sync(con: sqlite3.Connection, repo: Path, held: bool = False) -> str:
    """`sync`, under a name that the argument `sync` of open_index does not hide.
    `held`: the caller has the ledger's lock and itself repairs a number that is used
    twice; else that is done here, with no write transaction open, since a writer waits
    for the index while it holds the ledger."""
    for _ in range(TRIES - 1):
        try:
            return _synced(con, repo)
        except search.partsindex.Changed:  # a sync service at work: look again
            continue
        except search.partsindex.Doubles:
            if held or not core.store.end_doubles(repo):
                raise
    return _synced(con, repo)


def _synced(con: sqlite3.Connection, repo: Path) -> str:
    """As `sync`, tried once."""
    if _fresh(con, repo):
        return "fresh"
    if not _begin(con):
        return "stale"  # another session is writing: the old rows answer
    with con:  # commits, or rolls back when it raises
        # again: it may have synced meanwhile
        return "fresh" if _fresh(con, repo) else _filled(con, repo)


def sync(con: sqlite3.Connection, repo: Path) -> str:
    """Bring the index up to the ledger: 'fresh' (same size: the ledger is not
    read), 'tail' (the ledger grew: only the new lines are folded), 'part' (a weekly
    file came, went or was changed inside: that one is read anew), 'rebuild'
    (anything else: a shrunk or edited file, another kit, a tail that does
    not fold), or 'stale' when another session holds the write lock."""
    return _sync(con, repo)


def _filled(con: sqlite3.Connection, repo: Path) -> str:
    """The rows brought up to the ledger, whichever of its two forms it has, inside the
    caller's write transaction; what that took, as `sync` says it."""
    path: Path = _ledger_path(repo)
    st: os.stat_result = os.stat(path)  # first: what is written after it counts as new
    project: str | None = core.store.weekly(repo)
    if project is not None:
        how: str = search.partsindex.update(con, repo, project, _meta(con))
        _set_meta(con, path, {
            "project": project, "size": str(st.st_size), "mtime": str(st.st_mtime_ns),
        })
        if how != "tail":  # at least with the first line of each week
            _drop_shown(con)
        return how
    if how := _tail(con, path, _meta(con)):
        return how
    _refill(con, repo)
    return "rebuild"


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


def _is_path(ref: str) -> bool:
    """A ref that names a file, not a web address, a DOI or an arXiv number."""
    return "://" not in ref and not _NON_PATH_RE.match(ref)


def note_text(e: core.model.Entry) -> str:
    """The note of a folded entry as it is searched: with what caused a decision
    and what it turned down (`because`, `rejected`)."""
    more: list[object] = [e.extra.get(k) for k in ("because", "rejected")]
    return "\n".join([str(e.note), *(str(x) for x in more if x)])


def _text(x: object) -> str:
    """`x` when it is a text, else '': a field that a hand-written line may hold as
    anything."""
    return x if isinstance(x, str) else ""


def _entry_row(rid: int, uid: str, e: core.model.Entry) -> tuple[object, ...]:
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


def _link_rows(eid: str, e: core.model.Entry) -> list[tuple[str, str, str]]:
    """The rows of `links` that a folded entry gives, chains aside (`rechain`)."""
    links: list[tuple[str, str, str]] = [(eid, str(x), "link") for x in e.links]
    for kind in ("supersedes", "superseded_by"):
        if other := _text(e.extra.get(kind)):
            links.append((eid, other, kind))
    links += [(eid, x, "fixes") for x in core.status.fixes(e)]
    if e.type == "decision":  # whether both are in force: suspects()
        links += [  # one field at a time, as the add-time note (DB-145)
            (eid, x, "says-replaces")
            for said in (e.title, e.note, e.desc)
            for x in entry_ops.decisions.says_replaces(str(said))
            if x != eid
        ]
    return links


def _file_rows(eid: str, e: core.model.Entry) -> list[tuple[str, str, str]]:
    """The rows of `files` for a folded entry: changed files, old names, refs."""
    files: list[tuple[str, str, str]] = []
    for x in e.files:
        files.append((eid, norm_path(str(x["path"])), "file"))
        files.append((eid, norm_path(str(x["old"])), "old"))
    files += [
        (eid, norm_path(str(r), ref=True), "ref") for r in e.refs if _is_path(str(r))
    ]
    return [f for f in files if f[1]]


def _event_row(n: int, ev: core.model.Event) -> tuple[object, ...]:
    """The row of `events` for the ledger line with the number `n`."""
    # the fold has refused a line whose f is no object
    f: dict[str, object] = cast("dict[str, object]", ev["f"])
    keys: list[str] = ["unpin" if k == "pin" and f[k] is False else k for k in f]
    return (
        n, ev["ts"], ev["who"], ev["ev"], ev["id"], _text(ev.get("sid")),
        _text(f.get("status")), ",".join(sorted(keys)),
    )


def _fts_row(rid: int, e: core.model.Entry) -> tuple[object, ...]:
    """The words of an entry for the full-text table."""
    return rid, e.title, _text(e.extra.get("legacy_id")), e.desc, note_text(e)


def write_rows(
    con: sqlite3.Connection, state: core.model.State, keys: dict[str, Key],
    events: list[core.model.Line], with_fts: bool,
) -> set[str]:
    """Insert the rows of the entries `state`, each under its key, and of `events`
    (inside the caller's transaction; rows they replace are already deleted). Returns
    the ids the entries link to: their `cited` is to be recounted."""
    folded: list[tuple[int, core.model.Entry]] = [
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
                    _fts_row(rid, core.model.Entry(**json.loads(r["json"])))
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


def _set_meta(con: sqlite3.Connection, path: Path, more: dict[str, str]) -> None:
    """Keeps that the ledger at `path` is indexed, by whom and when, and `more`."""
    now: datetime = datetime.now(timezone.utc)
    about: dict[str, str] = {
        "ledger_path": str(path), "kit": _kit(),
        "built": now.isoformat(timespec="seconds"), **more,
    }
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", about.items())


def _of_bytes(raw: bytes, mtime: int, with_fts: bool) -> dict[str, str]:
    """For `_set_meta`: the bytes `raw` of the ledger are indexed, read when its mtime
    was `mtime`. Their hash is the guard that a later tail fold checks: of all of them,
    since a line may be changed by hand in the middle before another one is written at
    the end."""
    return {
        "size": str(len(raw)), "mtime": str(mtime), "lines": str(raw.count(b"\n")),
        "guard": hashlib.sha256(raw).hexdigest(), "fts": "1" if with_fts else "0",
    }


def _set_places(con: sqlite3.Connection, line: dict[int, int], before: int = 0) -> None:
    """Keeps which lines stand elsewhere in the file than their number in the index
    says. `line`: as `_by_time` gives it, for lines behind the first `before` ones."""
    moved: dict[int, int] = {
        before + now: before + n for n, now in line.items() if now != n
    }
    if moved:
        con.execute(
            "INSERT OR REPLACE INTO meta VALUES ('places', ?)",
            (json.dumps({**places(con), **moved}),),
        )


def places(con: sqlite3.Connection) -> dict[int, int]:
    """Number in the index -> line in the file, for the lines where the two differ
    (`_by_time`)."""
    row: sqlite3.Row | None = con.execute(
        "SELECT value FROM meta WHERE key = 'places'"
    ).fetchone()
    if row is None:
        return {}
    return {int(now): n for now, n in json.loads(row["value"]).items()}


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


# ---- the full rebuild ---------------------------------------------------------------


def rebuild(con: sqlite3.Connection, repo: Path) -> None:
    """Refill every derived table from the ledger in one transaction; `shown`
    stays, minus rows older than SHOWN_DAYS, and `vectors` stays (a row whose
    text changed is stale: vectors.py embeds it again). core.model.LedgerError
    when the ledger does not fold (nothing is changed then)."""
    con.execute("BEGIN IMMEDIATE")
    with con:  # commits, or rolls back when it raises
        con.execute("DELETE FROM meta")
        _filled(con, repo)


def clear(con: sqlite3.Connection) -> bool:
    """Empties every derived table; whether the full-text table can be filled."""
    for t in (*DERIVED, "meta"):
        con.execute(f"DELETE FROM {t}")
    return _has_fts(con) and clear_fts(con)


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


def _by_time(events: list[core.model.Line]) -> dict[int, int]:
    """Line number in the ledger -> the number the line has in the index. `events` are
    in the order of their times; the numbers go up with it, so that a query that sorts
    or compares lines goes by time. They differ only where git put a line of another
    computer below a later one."""
    lines: list[int] = [n for n, _ in events]
    return dict(zip(lines, sorted(lines)))


def _drop_shown(con: sqlite3.Connection) -> None:
    """Drops the `shown` rows that are older than SHOWN_DAYS."""
    cutoff: datetime = datetime.now(timezone.utc) - timedelta(days=SHOWN_DAYS)
    con.execute(
        "DELETE FROM shown WHERE ts < ?", (cutoff.isoformat(timespec="seconds"),)
    )


def _refill(con: sqlite3.Connection, repo: Path) -> None:
    """The full rebuild, inside the caller's write transaction."""
    path: Path = _ledger_path(repo)
    raw, mtime = core.store.read_file(repo)
    raw = raw[: _whole(raw)]
    events: list[core.model.Line] = core.store.parse(raw)
    if core.store.mended(repo, events):  # two entries had one number: read it again
        return _refill(con, repo)
    state: core.model.State = core.model.fold(events)
    uids: dict[str, str] = core.book.uids(raw, events)
    keys: dict[str, Key] = {x: Key(k, uids[x]) for k, x in enumerate(state, 1)}
    line: dict[int, int] = _by_time(events)
    events = [(line[n], ev) for n, ev in events]
    for x in state.values():
        x.lines = [line[n] for n in x.lines]
    with_fts: bool = clear(con)
    write_rows(con, state, keys, events, with_fts)
    recount(con)
    rechain(con)
    _drop_shown(con)
    _set_meta(con, path, _of_bytes(raw, mtime, with_fts))
    _set_places(con, line)
    moved: dict[str, str] = {  # entry (start of its add's line key) -> its number
        entry: eid
        for _, ev in events if ev["ev"] == "renumber"
        for eid, entry in core.clashes.on_field(ev).items()
    }
    if moved:
        con.execute("INSERT INTO meta VALUES ('moved', ?)", (json.dumps(moved),))


# ---- only the new lines -------------------------------------------------------------


class _Rebuild(Exception):
    """This index cannot be extended by the new lines: the ledger is read anew."""


@dataclass
class _Grown:
    """A ledger that has grown since it was indexed."""

    mtime: int
    lines: int  # of the indexed part
    head: bytes  # the indexed part
    tail: bytes  # the whole lines after it; none while the first is being written

    @classmethod
    def read(cls, path: Path, meta: dict[str, str]) -> _Grown:
        """What came after the bytes that `meta` calls indexed; `_Rebuild` when the
        ledger has not just grown."""
        try:
            size: int = int(meta["size"])
            lines: int = int(meta["lines"])
            guard: str = meta["guard"]
        except (KeyError, ValueError):
            raise _Rebuild from None
        if not _same_ledger(meta, path):
            raise _Rebuild
        with path.open("rb") as fh:
            mtime: int = os.fstat(fh.fileno()).st_mtime_ns
            data: bytes = fh.read()
        head, tail = data[:size], data[size:]
        if hashlib.sha256(head).hexdigest() != guard:
            raise _Rebuild  # shrunk, or the indexed part was edited (a union merge)
        if not tail:
            raise _Rebuild  # not grown, yet not fresh: touched
        return cls(mtime, lines, head, tail[: _whole(tail)])

    def repeats(self) -> bool:
        """One of the new lines stands in the indexed part too."""
        return any(
            x.strip() in self.head for x in self.tail.split(b"\n") if x.strip()
        )


def _refuse_older(
    con: sqlite3.Connection, new: _Grown, events: list[core.model.Line],
    moved: dict[str, str],
) -> None:
    """`_Rebuild` when one of the new lines `events` changes what is indexed or does not
    come after all of it. `moved`: as `_refill` stored it."""
    for _, ev in events:
        if ev.get("ev") == "renumber":
            raise _Rebuild  # it changes lines that are indexed
        if any(moved.get(k, x) != x for x, k in core.clashes.on_field(ev).items()):
            raise _Rebuild  # it means an entry by a number that one no longer has
    last: float = max((  # the latest per zone: there text sorts as time does
        core.model.time_of({"ts": r[0]}) or 0.0
        for r in con.execute("SELECT max(ts) FROM events GROUP BY substr(ts, 20)")
    ), default=0.0)
    times: list[float | None] = [core.model.time_of(ev) for _, ev in events]
    if any(at is None or at < last for at in times):
        raise _Rebuild
    if last in times and new.repeats():  # of the same second: maybe one line twice
        raise _Rebuild


def _folded(
    con: sqlite3.Connection, events: list[core.model.Line]
) -> tuple[core.model.State, dict[str, Key]]:
    """The entries that `events` name as they are after them, plus every stage (a
    claim line ends claims on other stages); and the keys of those that are indexed."""
    rows: list[sqlite3.Row] = con.execute(
        "SELECT rid, uid, id, json FROM entries WHERE type = 'stage'"
    ).fetchall()
    for eid in sorted({str(ev.get("id")) for _, ev in events}):
        rows += con.execute(
            "SELECT rid, uid, id, json FROM entries WHERE id = ? AND type != 'stage'",
            (eid,),
        ).fetchall()
    state: core.model.Folding = {
        r["id"]: core.model.Entry(**json.loads(r["json"])) for r in rows
    }
    core.model.fold(events, state)
    return state, {r["id"]: Key(r["rid"], r["uid"]) for r in rows}


def _tail(con: sqlite3.Connection, path: Path, meta: dict[str, str]) -> str:
    """Fold only the ledger lines after the indexed bytes, inside the caller's
    write transaction: 'tail' when done, 'fresh' when no whole new line is
    there yet, '' when this index cannot be extended (the caller rebuilds)."""
    try:
        new: _Grown = _Grown.read(path, meta)
        if not new.tail:
            return "fresh"
        rows: list[core.model.Line] = core.store.parse(new.tail)
        _refuse_older(con, new, rows, json.loads(meta.get("moved", "{}")))
        line: dict[int, int] = _by_time(rows)
        events: list[core.model.Line] = [(new.lines + line[n], ev) for n, ev in rows]
        state, keys = _folded(con, events)
    except (_Rebuild, core.model.LedgerError, OSError, TypeError, ValueError):
        return ""  # the rebuild raises the ledger's error with its real line
    with_fts: bool = meta.get("fts") == "1"
    if with_fts and not clear_fts(con, [k.rid for k in keys.values()]):
        return ""
    cited: set[str] = set(state)  # their rows are rewritten with cited 0
    for eid in keys:  # and what they linked to before may lose a citation
        cited.update(
            r["dst"]
            for r in con.execute("SELECT dst FROM links WHERE src = ?", (eid,))
        )
    con.executemany("DELETE FROM links WHERE src = ?", [(eid,) for eid in keys])
    con.executemany("DELETE FROM files WHERE id = ?", [(eid,) for eid in keys])
    top: int = con.execute("SELECT coalesce(max(rid), 0) FROM entries").fetchone()[0]
    # new entries follow in the order they were added, as in a rebuild
    for rid, (eid, uid) in enumerate(core.book.uids(new.tail, rows).items(), top + 1):
        keys[eid] = Key(rid, uid)
    cited |= write_rows(con, state, keys, events, with_fts)
    recount(con, sorted(cited))
    rechain(con)
    _set_meta(con, path, _of_bytes(new.head + new.tail, new.mtime, with_fts))
    _set_places(con, line, new.lines)
    return "tail"


# ---- what the index says of itself and of one entry ---------------------------------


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


def docs(con: sqlite3.Connection) -> list[tuple[str, str]]:
    """(id, title and desc) per entry in rid order: the one text a semantic
    provider embeds and scores (vectors.py stores its sha1)."""
    return [
        (r["id"], f"{r['title']} {json.loads(r['json']).get('desc', '')}".strip())
        for r in con.execute("SELECT id, title, json FROM entries ORDER BY rid")
    ]


# ---- shown: what a session was already told (not derived) ---------------------------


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
    """Notes that session `sid` was shown `keys`, as of now."""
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
