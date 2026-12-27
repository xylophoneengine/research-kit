"""Whether the index is up to date, and how it is brought there."""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import persistence
from research_kit.scripts.ledger.persistence import jsonl, sqlite

WAIT_MAX_S: float = 10.0  # so long a write waits for it, then it reads all lines itself
SHOWN_DAYS: int = 30  # `shown` rows older than this go on a full rebuild

TRIES: int = 5  # how often a weekly file may change while it is read


def memory(repo: Path, held: bool = False) -> sqlite3.Connection:
    """An index of `repo` that dies with the process, for when no file can be had.
    `held` as in `sync`."""
    con: sqlite3.Connection = sqlite.database.connect(":memory:")
    sqlite.database.schema(con)
    sync_held(con, repo, held)
    return con


def is_built(repo: Path, project: str) -> bool:
    """The index file holds the weekly ledger `project` of `repo`, if perhaps not its
    newest lines, or those of the project that `repo` was copied from. Builds
    nothing."""
    try:
        con: sqlite3.Connection = sqlite.database.open_file(repo)
        try:
            meta: dict[str, str] = index_meta(con)
        finally:
            con.close()
    except (sqlite3.Error, OSError) as e:
        return sqlite.database.doubt(e) and is_built(repo, project)
    return meta.get("project") == project


def is_behind(repo: Path) -> bool:
    """The index file is there and lacks lines of the ledger. Answers at once, also
    while another connection writes them: the file is not checked, nothing is built."""
    path: Path = sqlite.database.index_dir(repo) / sqlite.database.INDEX_FILE
    if not path.is_file():  # to connect would make one
        return False
    con: sqlite3.Connection = sqlite.database.connect(str(path))
    try:
        return not fresh(con, repo)
    except (sqlite3.Error, OSError, ledger.errors.LedgerError):
        return False
    finally:
        con.close()


def awaited(repo: Path, wait: bool = True) -> sqlite3.Connection:
    """As `persistence.reading.open_index`, for who holds the lock of a weekly ledger
    and is about to write: a session that has the index is waited for, WAIT_MAX_S at
    most, since a new number comes out of it. Without `wait` the lines are read at
    once, into memory. `update.Doubles` when a number is used twice: the caller repairs
    that."""
    until: float = time.monotonic() + WAIT_MAX_S * wait
    while time.monotonic() < until:
        try:
            con: sqlite3.Connection = sqlite.database.open_file(repo)
        except (sqlite3.Error, OSError) as e:
            if _is_busy(e):
                continue
            break
        good: bool = False
        try:
            sync_held(con, repo, held=True)
            con.execute("BEGIN")  # the first read after it fixes the rows
            good = fresh(con, repo)
        except sqlite3.Error as e:
            if not _is_busy(e) and not sqlite.database.doubt(e):
                break
        finally:
            if not good:
                con.close()
        if good:
            return con
    return memory(repo, held=True)


# ---- sync ---------------------------------------------------------------------------
def index_meta(con: sqlite3.Connection) -> dict[str, str]:
    """What the index says about itself: which bytes of which ledger it holds."""
    return {r["key"]: r["value"] for r in con.execute("SELECT key, value FROM meta")}


def same_ledger(meta: dict[str, str], path: Path) -> bool:
    """The index was built from the ledger at this place, by whichever version of rk:
    SCHEMA alone says how it was read."""
    return meta.get("ledger_path") == str(path) and "project" in meta


def _is_ours(con: sqlite3.Connection) -> bool:
    """The tables are those of this rk. `open_file` saw to that, but an rk with another
    SCHEMA may have made its own in the same file since."""
    have: int = con.execute("PRAGMA user_version").fetchone()[0]
    return have == sqlite.database.SCHEMA


def _look(repo: Path) -> os.stat_result:
    """Size and time of pm/ledger.jsonl. Where it is missing beside weekly files the
    refusal says the way out."""
    try:
        return os.stat(sqlite.database.ledger_path(repo))
    except FileNotFoundError:
        jsonl.weekly.check(repo, b"")
        raise


def fresh(con: sqlite3.Connection, repo: Path) -> bool:
    """Same size and same mtime as when it was indexed (a hand fix that keeps
    the length still moves the mtime), of every weekly file too, and no line of them
    that only an update of rk made readable."""
    meta: dict[str, str] = index_meta(con)
    path: Path = sqlite.database.ledger_path(repo)
    st: os.stat_result = _look(repo)
    return (
        _is_ours(con)
        and same_ledger(meta, path)
        and meta.get("size") == str(st.st_size)
        and meta.get("mtime") == str(st.st_mtime_ns)
        and sqlite.update.unchanged(con, repo)
        and not sqlite.update.waits(meta)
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


def sync_held(con: sqlite3.Connection, repo: Path, held: bool = False) -> str:
    """What `persistence.reading.sync` does and says. `held`: the caller has the
    ledger's lock and itself repairs a number that is used twice; else that is done
    here, with no write transaction open, since a writer waits for the index while it
    holds the ledger."""
    for _ in range(TRIES - 1):
        try:
            return _synced(con, repo)
        except sqlite.lines.Changed:  # a sync service at work: look again
            continue
        except sqlite.update.Doubles:
            if held or not persistence.repair.end_doubles(repo):
                raise
    return _synced(con, repo)


def _synced(con: sqlite3.Connection, repo: Path) -> str:
    """As `sync`, tried once."""
    if fresh(con, repo):
        return "fresh"
    if not _begin(con):
        return "stale"  # another session is writing: the old rows answer
    with con:  # commits, or rolls back when it raises
        # again: it may have synced meanwhile
        return "fresh" if fresh(con, repo) else _filled(con, repo)


def _filled(con: sqlite3.Connection, repo: Path) -> str:
    """The rows brought up to the ledger, inside the caller's write transaction; what
    that took, as `sync` says it. sqlite3.OperationalError when the tables are those of
    another rk: the next open makes them ours."""
    if not _is_ours(con):
        raise sqlite3.OperationalError("busy: another version of rk has just built it")
    path: Path = sqlite.database.ledger_path(repo)
    st: os.stat_result = _look(repo)  # first: what is written after it counts as new
    project: str = jsonl.weekly.weekly(repo)
    how: str = sqlite.update.update(con, repo, project, index_meta(con))
    set_meta(con, path, {
        "project": project, "size": str(st.st_size), "mtime": str(st.st_mtime_ns),
    })
    if how != "tail":  # at least with the first line of each week
        drop_shown(con)
    return how


def set_meta(con: sqlite3.Connection, path: Path, more: dict[str, str]) -> None:
    """Keeps that the ledger at `path` is indexed, by whom and when, and `more`."""
    now: datetime = datetime.now(timezone.utc)
    about: dict[str, str] = {
        "ledger_path": str(path), "kit": ledger.errors.kit_version(),
        "built": now.isoformat(timespec="seconds"), **more,
    }
    con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", about.items())


# ---- the full rebuild ---------------------------------------------------------------
def rebuild(con: sqlite3.Connection, repo: Path) -> None:
    """Refill every derived table from the ledger in one transaction; `shown`
    stays, minus rows older than SHOWN_DAYS, and `vectors` stays (a row whose
    text changed is stale: vectors.py embeds it again). errors.LedgerError
    when the ledger does not fold (nothing is changed then)."""
    con.execute("BEGIN IMMEDIATE")
    with con:  # commits, or rolls back when it raises
        con.execute("DELETE FROM meta")
        _filled(con, repo)


def drop_shown(con: sqlite3.Connection) -> None:
    """Drops the `shown` rows that are older than SHOWN_DAYS."""
    cutoff: datetime = datetime.now(timezone.utc) - timedelta(days=SHOWN_DAYS)
    con.execute(
        "DELETE FROM shown WHERE ts < ?", (cutoff.isoformat(timespec="seconds"),)
    )
