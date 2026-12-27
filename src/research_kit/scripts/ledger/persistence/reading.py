"""The doors by which everything above reads the ledger."""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterable
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import sqlite


def opened(repo: Path) -> sqlite.book.Book | None:
    """The entries of `repo` out of its index; None when the index does not hold the
    ledger as it is now (`persistence.reading.up_to_date`): then the lines must be
    folded."""
    con: sqlite3.Connection | None = up_to_date(repo)
    return None if con is None else sqlite.book.Book(sqlite.book.Source(con))


def lines_of(repo: Path, ids: Iterable[str]) -> dict[str, list[core.change.Line]]:
    """The lines about each entry of `ids`, in the order of their times. For all of
    them at once, as each call reads the whole ledger or opens the index."""
    with contextlib.closing(open_index(repo)) as con:
        return sqlite.lines.lines_of(con, repo, [*ids])


def places_of(repo: Path, numbers: Iterable[int]) -> dict[int, str]:
    """Where a person finds the lines `numbers`, each as
    "2026/12-W52-ledger.jsonl:17"."""
    with contextlib.closing(open_index(repo)) as con:
        return sqlite.lines.places_of(con, numbers)


def numbers_of(repo: Path, lines: Iterable[bytes]) -> set[int]:
    """The numbers under which `persistence.reading.read_events` gives the weekly
    `lines`."""
    with contextlib.closing(open_index(repo)) as con:
        return sqlite.lines.numbers_of(con, lines)


def read(repo: Path, room: int | None = None) -> str:
    """The `block` of the ledger in `repo`, or a line that it cannot be read: a rule
    that is missing without a word looks like no rule."""
    try:
        return entry_types.corrections.block(load(repo), room)
    except Exception:  # noqa: BLE001 - what comes after the list is printed all the same
        return (
            entry_types.corrections.UNREAD
            if room is None or len(entry_types.corrections.UNREAD) <= room
            else ""
        )


def read_events(repo: Path) -> list[core.change.Line]:
    """Every line that counts, in the order in which they count and under the numbers of
    now; under rk, double numbers are repaired first."""
    with contextlib.closing(open_index(repo)) as con:
        return sqlite.lines.all_lines(con, repo)


def load(repo: Path) -> core.entry.State:
    """Every entry of the ledger by its id, to read only: fetched from the index one by
    one, or folded from the lines while the index does not hold the ledger as it is. The
    second way refuses a broken ledger and repairs double numbers."""
    book: sqlite.book.Book | None = opened(repo)
    return entry_types.fold.fold(read_events(repo)) if book is None else book


def open_index(repo: Path) -> sqlite3.Connection:
    """The one door to the index of `repo`, for whoever answers from it: the file when
    it holds the ledger as it is (`up_to_date`), else an index in memory, made from the
    lines. Never raises for index trouble; LedgerError when the ledger is refused.
    Who also writes to the file calls `con.commit()` first: that ends the view on the
    checked rows, so nothing but the own write may come after it."""
    return up_to_date(repo) or sqlite.current.memory(repo)


def up_to_date(repo: Path) -> sqlite3.Connection | None:
    """The index file of `repo`, synced, when it holds every byte of the ledger; what is
    read from it stays as it is at this moment, whatever others write. None when it does
    not: no file can be had, another session writes it, or the ledger is refused or ends
    in half a line."""
    try:
        con: sqlite3.Connection = sqlite.database.open_file(repo)
    except (sqlite3.Error, OSError):
        return None
    good: bool = False
    again: bool = False
    try:
        sqlite.current.sync_held(con, repo)
        con.execute("BEGIN")  # the first read after it fixes the rows
        good = sqlite.current.fresh(con, repo)
    except (sqlite3.Error, OSError, ledger.errors.LedgerError) as e:
        again = sqlite.database.doubt(e)
    finally:
        if not good:
            con.close()
    if again:
        return up_to_date(repo)
    return con if good else None


def sync(con: sqlite3.Connection, repo: Path) -> str:
    """Bring the index up to the ledger: 'fresh' (same size: the ledger is not
    read), 'tail' (the ledger grew: only the new lines are folded), 'part' (a weekly
    file came, went or was changed inside: that one is read anew), 'rebuild'
    (anything else: a shrunk or edited file, another kit, a tail that does
    not fold), or 'stale' when another session holds the write lock."""
    return sqlite.current.sync_held(con, repo)
