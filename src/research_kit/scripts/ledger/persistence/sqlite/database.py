"""The index as a file: its place, its tables, whether it is sound."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from types import ModuleType

from research_kit.scripts.ledger.persistence import jsonl, sqlite


def index_error(err: Exception) -> str:
    """What the user reads of an error of SQLite, "" for any other error. A command that
    has not loaded sqlite3 cannot have one, and does not load it for this."""
    sqlite: ModuleType | None = sys.modules.get("sqlite3")
    if sqlite is None or not isinstance(err, sqlite.Error):
        return ""
    return (
        f"error: the index: {err}; look with rk recent whether the command logged "
        "something before you run it again. If the error stays, run `rk index drop`: "
        "rk then builds a new index from the ledger"
    )

# 2: entries.milestone, entries.cited, link kind says-replaces
# 3: no says-replaces link for a denied wording ("does not replace D-1"): same
#    tables, other rows, so an index of 2 is rebuilt
# 4: a denial anywhere in the clause, "no longer" and "was D-n" only in their
#    explicit forms (DB-138): other rows again
# 5: "instead of / rather than replacing", e.g., questions, conditions and
#    quoted wording are no claim (core.entry_types.wording.says_replaces,
#    DB-139..DB-143)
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
# 17: links of the kind rests_on
# 18: weekly files: lines of one moment go by their week first
# 19: says-replaces links by the short rule of core.entry_types.wording
# 20: `less` and `more` of a line; the last whole value of signed_off counts
# 21: lines.sum, which a new line names as the one it has `seen`; the table twice
# It goes up with each field that core.entry.Entry gets or loses too: entries.json holds
# them all, and two states of rk with one version number would read each other's rows.
# So it does with any change of what the rows say: over weekly files another version of
# rk is no reason to build anew (R21).
SCHEMA: int = 21
LEDGER_REL: str = "pm/ledger.jsonl"
INDEX_FILE: str = "ledger-2.sqlite"
DIR_ENV: str = "RK_INDEX_DIR"
LOCAL_DIR: str = ".index"  # next to the ledger when $RK_INDEX_DIR is unset
SOUND_FILE: str = f"{INDEX_FILE}-sound"  # how rk left the index file (`_sound_since`)
CHECK_S: float = 3600.0  # so long a check of the whole index file holds at most
CLOCK_S: float = 10.0  # so far a clock may be put right without a new start
MEND_FILE: str = "mend.lock"  # empty; locked by who deletes a damaged index
IGNORE_FILE: str = ".gitignore"
FTS_ENV: str = "RK_INDEX_FTS"  # "0" forces the scan backend

LOCK_TIMEOUT_S: float = 0.25  # wait for another session's sync, then go stale

# what persistence/sqlite/update.py keeps of the files and their lines
WEEKLY: tuple[str, ...] = (
    "parts", "places", "lines", "bad", "moves", "names", "orphans", "twice"
)
DERIVED: tuple[str, ...] = ("entries", "events", "links", "files", *WEEKLY)

_DDL: tuple[str, ...] = (
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS entries("
    "rid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, type TEXT NOT NULL, "
    "title TEXT NOT NULL, status TEXT NOT NULL, owner TEXT NOT NULL, "
    "stage TEXT NOT NULL, label TEXT NOT NULL, created TEXT NOT NULL, "
    "updated TEXT NOT NULL, pin INTEGER NOT NULL, inforce INTEGER NOT NULL, "
    "milestone TEXT NOT NULL, cited INTEGER NOT NULL, "
    "first_line INTEGER NOT NULL, last_line INTEGER NOT NULL, json TEXT NOT NULL, "
    # the fixed id, the two parts of `id`, and `created` in seconds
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
    "hash INTEGER NOT NULL UNIQUE, uid TEXT NOT NULL, at REAL NOT NULL, "
    "sum TEXT NOT NULL)",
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
    # lines that add another entry with the fixed id of an earlier one; both titles
    "CREATE TABLE IF NOT EXISTS twice(uid TEXT NOT NULL, line INTEGER NOT NULL, "
    "title TEXT NOT NULL, other TEXT NOT NULL)",
    # lines that stood in a file and are in none now; kept like shown
    "CREATE TABLE IF NOT EXISTS gone(hash INTEGER PRIMARY KEY, part TEXT NOT NULL, "
    "id TEXT NOT NULL)",
)
_FTS_DDL: str = (  # without the texts, which entries.json holds
    "CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5("
    "title, label, desc, note, tokenize = 'porter unicode61', content = '')"
)


def ledger_path(repo: Path) -> Path:
    """The ledger of `repo`, links followed: one ledger, one path."""
    return (repo / LEDGER_REL).resolve()


def index_dir(repo: Path) -> Path:
    """`.index` next to the ledger (`pm/.index`, one per project, shared by its
    worktrees). With $RK_INDEX_DIR set: `<that>/<key>`, key = first 16 hex of
    sha256 of the ledger's resolved absolute path."""
    ledger: Path = ledger_path(repo)
    base: str = os.environ.get(DIR_ENV, "").strip()
    if not base:
        return ledger.parent / LOCAL_DIR
    key: str = hashlib.sha256(str(ledger).encode("utf-8")).hexdigest()
    return Path(base) / key[:16]


class _Index(sqlite3.Connection):
    """A connection to an index file. The last one that is closed brings the write-ahead
    log into the file, which rk itself changes so: it stays known as sound."""

    sound: Path | None = None  # the file, once `_open_sound` has let it through

    def close(self) -> None:
        """Closes it. A file that another program changed meanwhile is not vouched
        for."""
        since: float | None = None
        if self.sound is not None and not sys.is_finalizing():  # then no file opens
            since = _sound_since(self.sound)
        super().close()
        if self.sound is not None and since is not None:
            _keep_sound(self.sound, since)


def connect(target: str) -> _Index:
    """A connection that begins no transaction by itself and gives rows by name; its
    queries sort times with instant(), the function above."""
    con: _Index = sqlite3.connect(
        target, timeout=LOCK_TIMEOUT_S, isolation_level=None, factory=_Index
    )
    con.row_factory = sqlite3.Row
    con.create_function("instant", 1, sqlite.transform.instant)
    return con


def _has_fts(con: sqlite3.Connection) -> bool:
    """The index has the full-text table; this Python may still be unable to use it."""
    found: sqlite3.Row | None = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'fts'"
    ).fetchone()
    return found is not None


def schema(con: sqlite3.Connection) -> None:
    """Create the tables (derived ones afresh when the stored schema is another
    version, or when `meta` is gone, which says what they hold); `shown` and `vectors`
    are never dropped."""
    have: int = con.execute("PRAGMA user_version").fetchone()[0]
    if have == SCHEMA and con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'"
    ).fetchone():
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

# To read the whole file at each open costs more than any answer. SQLite keeps a file
# whole over a power cut as long as the disk does what it says; what is left are a disk
# that does not, and other programs (a sync service, a copy, a backup put back). So rk
# notes how it left the file, and checks it when it finds another one, after a new start
# of the computer, once an hour, when SQLite calls it damaged (`doubt`), and while a
# write-ahead log lies beside it, which may be an old one that such a program put back.
_opened: set[Path] = set()  # the index files that this process has used
_doubted: set[Path] = set()  # those of them that SQLite called damaged


def _look(path: Path) -> list[int]:
    """What another program cannot leave as it was when it changes or replaces the
    file."""
    st: os.stat_result = path.stat()
    return [st.st_ino, st.st_size, st.st_mtime_ns]


def _started() -> float:
    """The time at which this computer was started, by a clock that goes on while it
    sleeps."""
    clock: int | None = getattr(
        time, "CLOCK_BOOTTIME", getattr(time, "CLOCK_MONOTONIC", None)
    )
    up: float = time.monotonic() if clock is None else time.clock_gettime(clock)
    return time.time() - up


def _sound_since(path: Path) -> float | None:
    """When all of the index file `path` was read and found sound; None when that no
    longer says anything about it."""
    try:
        kept: dict[str, object] = json.loads(
            path.with_name(SOUND_FILE).read_text(encoding="utf-8")
        )
        checked, started = float(str(kept["checked"])), float(str(kept["started"]))
        good: bool = kept["file"] == _look(path)
    except (OSError, ValueError, KeyError, TypeError):  # none, or half of one
        return None
    good = good and abs(started - _started()) < CLOCK_S
    return checked if good and 0 <= time.time() - checked < CHECK_S else None


def _has_log(path: Path) -> bool:
    """A write-ahead log with changes lies beside the index file `path`: of a session
    that has it open or was killed, or an old one."""
    try:
        return path.with_name(f"{path.name}-wal").stat().st_size > 0
    except OSError:  # none
        return False


def _keep_sound(path: Path, checked: float, look: list[int] | None = None) -> None:
    """Notes that rk left the index file `path` as it is, or as `look` says, and that
    all of it was read at the time `checked`. Without the note it is read again."""
    try:
        text: str = json.dumps({
            "file": look or _look(path), "started": _started(), "checked": checked,
        })
        path.with_name(SOUND_FILE).write_bytes(text.encode("ascii"))
    except OSError:
        pass


def doubt(err: Exception) -> bool:
    """`err` came in the middle of a use of the index. When it says that the file is
    damaged, the next open reads all of it. True: for the first time in this process, so
    that who only reads may do it once more."""
    if type(err) is not sqlite3.DatabaseError:  # its subclasses: locked, a wrong query
        return False
    for path in list(_opened):  # another thread may open one
        try:
            path.with_name(SOUND_FILE).unlink()
        except OSError:
            pass
    first: bool = not _opened <= _doubted
    _doubted.update(_opened)
    return first


def damaged(repo: Path) -> bool:
    """The index file is there and cannot be read whole. One that is locked or that
    may not be opened is not damaged."""
    path: Path = index_dir(repo) / INDEX_FILE
    if not path.is_file():
        return False
    con: sqlite3.Connection | None = None
    try:
        con = connect(str(path))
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
    if not (folder / INDEX_FILE).is_file():
        jsonl.weekly.refuse_unmoved(repo)  # there no byte of the project changes
    local: bool = not os.environ.get(DIR_ENV, "").strip()
    # in the project: pm/ is there already (the ledger is in it), never made here
    folder.mkdir(mode=0o700, parents=not local, exist_ok=True)
    ignore: Path = folder / IGNORE_FILE
    if local and not ignore.exists():
        ignore.write_bytes(b"*\n")  # git sees nothing in here, this file included
    return folder


def _open_sound(path: Path) -> sqlite3.Connection | None:
    """The connection to the index file `path`, which is as rk left it or checked now,
    schema in place; None when another session has put a new file there meanwhile.
    sqlite3.DatabaseError when it is damaged."""
    was: os.stat_result | None = path.stat() if path.exists() else None
    look: list[int] | None = _look(path) if was else None
    # `_look` does not see the log, which SQLite takes in when it opens the file
    since: float | None = None if _has_log(path) else _sound_since(path)
    con: _Index = connect(str(path))
    try:
        try:
            con.execute("PRAGMA journal_mode = WAL")  # readers never block
            # not OFF: after a power cut the file may lack its last changes, but never
            # hold half of one, which would look up to date and show old entries
            con.execute("PRAGMA synchronous = NORMAL")
            con.execute("PRAGMA cell_size_check = ON")  # a damaged page says so sooner
        except sqlite3.OperationalError:
            pass  # locked or read-only: the default journal works too
        if since is None:
            _check(con)
        if was and not os.path.samestat(was, path.stat()):
            # another session has built it anew: this is the deleted file, sound
            # only as long as the -wal file of the new one covers it
            con.close()
            return None
        schema(con)
        if since is None:
            _keep_sound(path, time.time(), look)
    except BaseException:
        con.close()
        raise
    con.sound = path
    _opened.add(path)
    return con


def open_file(repo: Path) -> sqlite3.Connection:
    """The index file's connection (`_open_sound`). sqlite3.Error or OSError when it
    cannot be had. A damaged file is deleted and made anew, once: it holds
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
        if not jsonl.lock.try_lock(fh):
            return False
        if damaged(repo):
            for tail in ("", "-wal", "-shm", "-sound"):
                Path(str(path) + tail).unlink(missing_ok=True)
    return True


def is_memory(con: sqlite3.Connection) -> bool:
    """True for the in-memory fallback: `shown` does not outlive the process."""
    return not con.execute("PRAGMA database_list").fetchone()[2]


def is_held(repo: Path) -> bool:
    """Asked when `is_memory`: True when another session has the index file just now,
    since it is there and can be written; False when no file can be had."""
    path: Path = index_dir(repo) / INDEX_FILE
    return path.is_file() and all(os.access(p, os.W_OK) for p in (path, path.parent))


def clear(con: sqlite3.Connection) -> bool:
    """Empties every derived table; whether the full-text table can be filled."""
    for t in (*DERIVED, "meta"):
        con.execute(f"DELETE FROM {t}")
    return _has_fts(con) and sqlite.transform.clear_fts(con)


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
