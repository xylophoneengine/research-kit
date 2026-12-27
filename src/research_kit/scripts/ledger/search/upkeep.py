"""rk index: what the derived index holds, and to rebuild it, delete it or fill in
the vectors of search by meaning.
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from pathlib import Path

from research_kit.scripts.ledger import arguments, persistence, search
from research_kit.scripts.ledger.persistence import jsonl, sqlite

# rk index on a damaged file
INDEX_MENDED: str = (
    "index: the file was damaged; rk deleted it and built it anew from the ledger, "
    "which was not touched; nothing to do"
)
# the same with search by meaning on: its stored vectors went with the file
INDEX_MENDED_EMBED: str = INDEX_MENDED.replace(
    "nothing to do", "for search by meaning: rk index --embed"
)
INDEX_HELD: str = (
    "index: the file is damaged and rk cannot delete it (another program has it open, "
    "or the folder is read-only); nothing was written and searches work, but slower; "
    "close the other sessions and the viewer, then run rk index"
)

# ---- rk index -----------------------------------------------------------------------


def index_options(
    commands: argparse._SubParsersAction[argparse.ArgumentParser],
    common: argparse.ArgumentParser,
) -> None:
    """The options of rk index."""
    p: argparse.ArgumentParser = arguments.options.add_command(
        commands, common, "index", "The derived index (pm/.index): status (default), "
        "rebuild, drop, path."
    )
    p.add_argument("action", nargs="?", default="status",
                   choices=("status", "rebuild", "drop", "path"))
    p.add_argument("--embed", action="store_true",
                   help="then embed every entry without a fresh vector (meaning-"
                   "based search: the `semantic` key of pm/config.json)")


def _drop_index(folder: Path) -> int:
    """rk index drop: deletes the index files; it is derived, and whoever reads it next
    builds it: over weekly files that is the end of this very call (rk.py's `_tell`).
    Leaves the index of an older rk. Refuses when a file cannot be deleted."""
    files: list[Path] = sorted(folder.glob(f"{sqlite.database.INDEX_FILE}*"))
    for f in files:
        try:
            f.unlink()
        except OSError as e:
            raise search.lookup.RecallError(
                f"{f.name} in {folder} stays: {e.strerror}"
            ) from None
    if files:
        try:
            folder.rmdir()
        except OSError:
            pass  # something else lives there: leave it
    print("index: dropped" if files else "index: nothing to drop")
    return 0


def _refresh(repo: Path, anew: bool) -> str:
    """Brings the index file up to the ledger, or builds it `anew`; what that took. Of
    an index in memory when no file can be had."""
    try:
        con: sqlite3.Connection = sqlite.database.open_file(repo)
    except (sqlite3.Error, OSError) as e:
        sqlite.database.doubt(e)
        con = sqlite.current.memory(repo)
    try:
        if anew:
            t0: float = time.monotonic()
            sqlite.current.rebuild(con, repo)
            return f"{int((time.monotonic() - t0) * 1000)} ms"
        state: str = persistence.reading.sync(con, repo)
    finally:
        con.close()
    kb: int = round(sum(f.stat().st_size for f in jsonl.weekly.files(repo)) / 1024)
    return f"{state} (ledger {kb} KB)"


def _embed_index(repo: Path, con: sqlite3.Connection, setup: str) -> int:
    """rk index --embed: a vector for every entry without a fresh one. Prints the count
    or why there is none; 1 when some entry still lacks one."""
    if not setup:
        print('vectors: off (no "semantic" key in pm/config.json; rk semantic on)')
        return 1
    folder, why = search.semantic.ready(setup)
    if folder is None:
        print(f"vectors: {why}")
        return 1
    return search.semantic.embed_all(repo, con, folder)


def cmd_index(a: argparse.Namespace) -> int:
    """rk index: path and drop, or the index brought up to date and what it holds."""
    repo: Path = arguments.checks.repo_of(a)
    folder: Path = sqlite.database.index_dir(repo)
    if a.embed and a.action not in ("status", "rebuild"):
        raise search.lookup.RecallError("--embed goes with status or rebuild")
    if a.action == "path":
        print(folder)
        return 0
    if a.action == "drop":
        return _drop_index(folder)
    damaged: bool = sqlite.database.damaged(repo)  # asked first: to open it mends it
    took: str = _refresh(repo, a.action == "rebuild")
    with search.lookup.Opened(repo) as con:
        if damaged and sqlite.database.is_memory(con):
            print(INDEX_HELD)
            return 1
        setup: str = search.find.semantic_setup(repo)
        if damaged:
            print(INDEX_MENDED_EMBED if setup and not a.embed else INDEX_MENDED)
        n: int = con.execute("SELECT count(*) FROM entries").fetchone()[0]
        m: int = con.execute("SELECT count(*) FROM events").fetchone()[0]
        print(f"index: {n} entries, {m} events, {sqlite.database.backend(con)}, {took}")
        # without --embed neither vectors.py nor semantic.py is loaded (D-303)
        return _embed_index(repo, con, setup) if a.embed else 0
