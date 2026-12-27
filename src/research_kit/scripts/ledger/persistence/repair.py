"""A number that two entries got: the later one gets the next free one."""

from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, persistence, project
from research_kit.scripts.ledger.persistence import jsonl, sqlite


# ---- writing into weekly files; all of it under the ledger's lock --------------------
def current(repo: Path) -> sqlite.book.Book:
    """The entries as the files are now, out of an index that holds every line. Under rk
    a number that two entries have is repaired first."""
    try:
        return sqlite.book.Book(sqlite.book.Source(sqlite.current.awaited(repo)))
    except sqlite.update.Doubles:
        if not REPAIRS.on:
            raise
    REPAIRS.keep(repair(repo, "rk"))
    return sqlite.book.Book(sqlite.book.Source(sqlite.current.awaited(repo)))


def repair(repo: Path, who: str) -> list[str]:
    """Gives each entry a number of its own where two computers used one twice, by lines
    of `who`; a receipt for each entry that moved."""
    said: list[str] = []
    for _ in range(
        sqlite.current.TRIES
    ):  # a repair may meet the one of a third computer
        try:
            state: sqlite.book.Book = sqlite.book.Book(
                sqlite.book.Source(sqlite.current.awaited(repo))
            )
        except sqlite.update.Doubles as double:
            jsonl.append.write_lines(repo, [
                jsonl.line.summed({
                    **project.session.make_event(who, "renumber", x.old, {"to": x.new}),
                    "ids": {x.old: x.uid, x.new: x.uid}, "seen": x.seen,
                })
                for x in double.moves
            ])
            said += [
                core.numbers.moved_line([x.old], x.title, x.new) for x in double.moves
            ]
            continue
        if said:
            persistence.status_file.write_status(repo, state, after_write=True)
        return said
    raise ledger.errors.LedgerError(
        f"{ledger.constants.DIR_REL}: a number that two entries have could not be "
        "repaired; "
        "run the command again"
    )


class Repairs:
    """Whether what reads or writes the ledger first repairs double numbers
    (`end_doubles`, `current`), and the receipts of that which the user has yet to be
    told. It is on while rk.py's main runs a command. The process has one, REPAIRS, and
    no function takes it as an argument: `load` has dozens of callers that know nothing
    of repairs, and rk's own threads (the viewer, a hook's lookup) must repair too."""

    def __init__(self) -> None:
        """Off, with nothing to tell."""
        self.on: bool = False
        self._said: list[str] = []

    def start(self) -> bool:
        """Switches it on; False when it was on, for a command within another."""
        first: bool = not self.on
        self.on = True
        if first:
            WROTE.set(False)
        return first

    def stop(self) -> None:
        """Switches it off; the receipts stay until `take`."""
        self.on = False

    def keep(self, said: list[str]) -> None:
        """Keeps the receipts `said` until `take`."""
        self._said.extend(said)

    def take(self) -> list[str]:
        """The receipts, each handed out once."""
        said: list[str] = self._said[:]
        self._said.clear()
        return said

REPAIRS: Repairs = Repairs()

# the command has written its lines (`append`): it must not be run again. Of this thread
# only, since those of the viewer write while its main one waits
WROTE: ContextVar[bool] = ContextVar("WROTE", default=False)


def wrote() -> bool:
    """The rk command that runs has changed the ledger."""
    return REPAIRS.on and WROTE.get()


def repair_double(repo: Path, who: str) -> list[str]:
    """`repair` under the ledger's lock. Whoever reads the index may come here, also
    one who holds that lock."""
    with jsonl.lock.locked(repo) as fh:
        fh.seek(0)
        jsonl.weekly.check(repo, fh.read())
        return repair(repo, who)


def end_doubles(repo: Path) -> bool:
    """Under rk (REPAIRS.on): repairs the numbers that two entries have, REPAIRS keeps
    the receipts. False when it may not, or when the ledger cannot be written."""
    if not REPAIRS.on:
        return False
    try:
        REPAIRS.keep(repair_double(repo, "rk"))
    except OSError:
        return False
    return True
