"""The door by which every command writes: checked, locked, all or none."""

from __future__ import annotations

import secrets
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, persistence
from research_kit.scripts.ledger.core import entry_types
from research_kit.scripts.ledger.persistence import jsonl, sqlite

# to who might run a command again that has failed after its write
IN_LEDGER: str = (
    "the change is in the ledger, rk recent shows it. Do not repeat the command"
)
TO_FINISH: str = (
    "the change is in the ledger. Run the command again: it does what is still "
    "missing, or says that nothing is"
)

# the commands with more to do after their write that a second run does; all others
# have nothing left to do then but to say what they did
UNFINISHED: tuple[str, ...] = ("migrate", "stage-close", "stage-rename", "task-brief")


def ready(
    state: sqlite.book.Book, new: list[core.change.Event]
) -> tuple[list[bytes], sqlite.book.Layer]:
    """(the lines `new` as they are written, the entries after them). Each says which
    entries it means by their fixed ids, and is not dated before the last change of its
    entry. Refuses one that does not fit the entries `state`."""
    made: dict[str, str] = {}
    for ev in new:
        jsonl.line.refuse_half(ev)
        if ev["ev"] == "add":
            uid: str = secrets.token_hex(8)
            while uid in made.values() or state.id_of(uid):  # drawn before (D-819)
                uid = secrets.token_hex(8)
            made[str(ev["id"])] = uid
    new = _parted(new, state)
    for ev in new:
        ev["ids"] = {
            x: made.get(x) or state.uid(x)
            for x in core.numbers.named_ids(ev) if x in made or x in state
        }
    lines: list[bytes] = dated(new, state)
    after: sqlite.book.Layer = sqlite.book.Layer(state)
    changed: list[core.entry.Entry] = [
        state[eid] for eid in {str(ev["id"]) for ev in new} if eid in state
    ]
    if any(ev["ev"] == "claim" for ev in new):  # it ends the one on another stage
        changed += state.part(sqlite.book.STAGES).values()
    for e in changed:  # `state` stays as it is
        after[e.id] = replace(e, extra=dict(e.extra), lines=list(e.lines))
    entry_types.fold.fold_as_given(
        [(0, ev) for ev in new], after.part(sqlite.book.STAGES)
    )
    return lines, after


def _parted(
    new: list[core.change.Event], state: core.entry.State
) -> list[core.change.Event]:
    """The lines `new` with only what each changes in its entry (`core.entry.parted`),
    of several about one entry each against the one before."""
    now: dict[str, core.entry.Entry] = {}
    out: list[core.change.Event] = []
    for ev in new:
        e: core.entry.Entry | None = now.get(eid := str(ev["id"]), state.get(eid))
        if ev["ev"] == "set" and e is not None:
            now[eid] = replace(e, extra=dict(e.extra))
            core.entry.apply_fields(now[eid], core.change.fields(ev["f"]), 0)
            ev = core.entry.parted(ev, e)
        out.append(ev)
    return out


def after_write(cmd: str) -> str:
    """What to do about the command `cmd`, which failed after its write."""
    return TO_FINISH if cmd in UNFINISHED else IN_LEDGER


def broke_off(err: Exception, cmd: str) -> int:
    """Says that `err` ended the command `cmd` after its write; the exit code. An error
    only when it has to run again, as one that fails is run again (`reopened`)."""
    sqlite.database.doubt(err)
    left: bool = cmd in UNFINISHED
    print(
        f"{'error' if left else 'warning'}: {after_write(cmd)}. What it does after the "
        f"write broke off ({type(err).__name__}: {err})",
        file=sys.stderr,
    )
    return int(left)


def reopened(
    repo: Path, before: sqlite.book.Book, after: sqlite.book.Layer, lines: list[bytes]
) -> core.entry.State:
    """The entries after a write of `lines`, out of the index; `after` when it cannot
    take them in now, or when git or a sync service has just taken them out (the caller
    looks for that last). A warning at most and no error: a command that fails is run
    again, and its entry would be there twice."""
    con: sqlite3.Connection = before.source.con
    if con.in_transaction and _keeps_writers_out(con):
        con.execute("COMMIT")
    try:
        # who holds the index was waited for already when `before` is in memory
        state: sqlite.book.Book = sqlite.book.Book(
            sqlite.book.Source(
                sqlite.current.awaited(  # a Source closes it, always
                    repo, wait=not sqlite.database.is_memory(con)
                )
            )
        )
        if not all(sqlite.lines.holds(state.source.con, x) for x in lines):
            return after
        persistence.status_file.write_status(repo, state, after_write=True)
        return state
    except sqlite.update.Doubles as double:
        why: str = (
            "Meanwhile another computer's entry came with the same number "
            f"({', '.join(double.twice)}): the next rk command gives one of the two "
            "another number and says so"
        )
    except Exception as err:  # noqa: BLE001 - whatever it is, the lines are written
        sqlite.database.doubt(err)  # else the next command trusts a damaged file
        # what is said to who has yet to write would be wrong here
        early: bool = "nothing was written" in str(err).lower()
        why = (
            f"But rk cannot read it again{'' if early else f' ({err})'}: the next "
            "command puts that right or says what to do, and "
            f"{ledger.constants.STATUS_REL} is brought up to date then"
        )
    print(
        f"warning: {IN_LEDGER}, unless an error below asks for it. {why}",
        file=sys.stderr,
    )
    return after


def _keeps_writers_out(con: sqlite3.Connection) -> bool:
    """Whether a reader of the index file keeps others from writing it: so where SQLite
    has no write-ahead log, as on a network drive."""
    return con.execute("PRAGMA journal_mode").fetchone()[0] != "wal"


def put_back(repo: Path, lines: list[bytes]) -> bool:
    """Writes those of `lines` once more that are `missing`; False when all of them are
    there."""
    gone: list[bytes] = jsonl.append.missing(repo, lines)
    if not gone:
        return False
    jsonl.append.write_lines(repo, gone)
    try:
        persistence.status_file.write_status(
            repo, persistence.repair.current(repo), after_write=True
        )
    except Exception:  # noqa: BLE001 - the lines are written; the next write shows them
        pass
    return True


def _not_written(err: OSError | jsonl.weekly.Unreadable) -> ledger.errors.LedgerError:
    """The refusal for a file error before the write."""
    cause: OSError = err.err if isinstance(err, jsonl.weekly.Unreadable) else err
    return ledger.errors.LedgerError(
        f"{jsonl.weekly.file_error(cause)}: nothing was written; put that right, then "
        "run the "
        "command again"
    )


def _put_back(repo: Path, data: bytes) -> bool:
    """`put_back` for the lines of `data`, under the lock of the ledger that is there
    now. LedgerError, and nothing written, for one that `check` refuses."""
    with jsonl.lock.open_ledger(repo) as fh:
        try:
            fh.seek(0)
            jsonl.weekly.check(repo, fh.read())
            return put_back(repo, [x for x in data.split(b"\n") if x])
        finally:
            jsonl.lock.unlock(fh)


def _make_sure(repo: Path, data: bytes, until: float) -> None:
    """After a write while git was at work, or into a file that was replaced: the lines
    `data` are in the ledger once git is done, or one line says that rk cannot tell."""
    try:
        for _ in range(jsonl.lock.OPEN_TRIES):
            done: bool = jsonl.lock.let_git_finish(repo, until)
            if not _put_back(repo, data) and done:
                return
            if not done:
                break
    except (OSError, ledger.errors.LedgerError):
        pass
    ids: str = jsonl.written.ids_in(data.split(b"\n"))
    print(
        "warning: git or a sync service was still at work on "
        f"{ledger.constants.LEDGER_REL}, so rk "
        f"cannot make sure that what it wrote on {ids} stays in it: when git is done, "
        f"look with rk show {ids.split(',')[0]}, and run the command again if it is "
        "missing",
        file=sys.stderr,
    )


def dated(new: list[core.change.Event], state: sqlite.book.Book) -> list[bytes]:
    """`new` as they are written, each so that it counts (D-656): not dated before the
    last change of its entry in `state` (a clock that is behind, `by_time`), and a
    second later while the ledger has the same line already (`numbered_lines` takes one
    of two). A change names as `seen` the last line of its entry that is known here
    (D-816): no rk judges by it yet, and no later one could find it out."""
    lines: list[bytes] = []
    latest: dict[str, tuple[object, str]] = {}  # id -> ts, sum of its last line
    for ev in new:
        eid: str = str(ev["id"])
        if eid not in latest and eid in state:
            latest[eid] = state[eid].updated, state.last_sum(eid)
        known, seen = latest.get(eid, ("", ""))
        at: float | None = core.change.time_of(ev)
        if at is not None and at < (core.change.time_of({"ts": known}) or 0.0):
            ev["ts"] = known
        if ev["ev"] != "add":
            ev["seen"] = seen
        while sqlite.lines.holds(state.source.con, line := jsonl.line.summed(ev)):
            if at is None:
                break
            ev["ts"] = (
                datetime.fromisoformat(str(ev["ts"])) + timedelta(seconds=1)
            ).isoformat()
        lines.append(line)
        latest[eid] = ev["ts"], jsonl.line.sum_of(line)
    return lines


# ---- writing ------------------------------------------------------------------------
class _Write:
    """One call of `append`: what it has read, and how far it is."""

    def __init__(self, repo: Path) -> None:
        """Reads nothing yet; the time it may wait for git runs from here."""
        self.repo: Path = repo
        self.path: Path = repo / ledger.constants.LEDGER_REL
        self.until: float = time.monotonic() + jsonl.lock.GIT_MAX_S
        self.raw: bytes = b""  # the marker as it was read
        self.data: bytes = b""  # the new lines
        self.written: bool = False  # from then on nothing is undone
        self.sure: bool = True  # the lines are in the ledger that is there now

    def lock(self) -> BinaryIO:
        """The marker with its lock taken; refuses a repo without one."""
        # it may have written half of the file so far
        jsonl.lock.let_git_finish(self.repo, self.until)
        if not self.path.is_file():
            jsonl.weekly.check(self.repo, b"")
            raise ledger.errors.LedgerError(
                f"no {ledger.constants.LEDGER_REL} in {self.repo}; run rk init"
            )
        return jsonl.lock.open_ledger(self.repo)

    def read(self, fh: BinaryIO) -> sqlite.book.Book:
        """The entries of the ledger; under rk, double numbers are repaired first."""
        fh.seek(0)
        self.raw = fh.read()
        jsonl.weekly.check(self.repo, self.raw)
        return persistence.repair.current(self.repo)

    def write(
        self, fh: BinaryIO, new: list[core.change.Event], before: sqlite.book.Book
    ) -> core.entry.State:
        """Appends the lines `new` to the ledger, whose entries are `before`; the
        entries after it. Refuses, and writes nothing, when a line does not fit. `fh` is
        the marker and holds the lock."""
        lines, after = ready(before, new)
        self.data = b"\n".join(lines) + b"\n"
        if not ledger.constants.WINDOWS:  # there git waits: it replaces no open file
            jsonl.lock.let_git_finish(self.repo, self.until)  # it may have begun since
        if not jsonl.lock.is_file(
            fh, self.path
        ):  # and with it, perhaps, the form of the ledger
            raise ledger.errors.LedgerError(jsonl.weekly.REPLACED)
        jsonl.append.write_lines(self.repo, lines)
        self.written = True
        if persistence.repair.REPAIRS.on:
            jsonl.written.keep_written(self.repo, self.raw, self.data)
        state: core.entry.State = reopened(self.repo, before, after, lines)
        try:  # last, since the index may have been waited for
            self.sure = (
                jsonl.lock.is_file(fh, self.path)
                and not jsonl.append.missing(self.repo, lines)
                and not jsonl.lock.git_at_work(self.repo)
            )
        except OSError:  # a file that cannot be read now; the lines are written
            self.sure = False
        return state


def append(
    repo: Path,
    build: Callable[[core.entry.State], list[core.change.Event]],
    undo: Callable[[], None] | None = None,
) -> core.entry.State:
    """Lock, fold, build events from the current state, append them.

    A LedgerError from `build` (or from validating its events) writes nothing.
    `undo` runs when anything fails before the lines are written (flushed), never
    after: under the lock once it is held, else (no ledger, a ledger that cannot
    be opened, an interrupted wait for the lock: crit1 T-427 M1) right away. A
    failure after the write leaves the ledger and what `build` did both new.

    A new line never gets an earlier time than the last change of its entry that
    this computer knows. One that already stands in the file gets a second more
    (`dated`, D-656).

    A file error before the write is a LedgerError that says nothing was written;
    one after it is a warning, since a command that fails is run again and would
    log its entry twice.

    git or a sync service may put another file in the ledger's place meanwhile: the
    lines then go into that one (`_put_back`), at the latest once git is done.
    """
    job: _Write = _Write(repo)
    try:
        fh: BinaryIO = job.lock()
    except BaseException as err:
        if undo is not None:
            undo()
        if isinstance(err, (OSError, jsonl.weekly.Unreadable)):
            raise _not_written(err) from None
        raise
    with fh:
        try:
            before: sqlite.book.Book = job.read(fh)
            state: core.entry.State = before
            new: list[core.change.Event] = build(before)
            if new:
                state = job.write(fh, new, before)
            else:
                job.written = True  # nothing to write, nothing to undo
                persistence.status_file.write_status(repo, state)
        except (OSError, jsonl.weekly.Unreadable) as err:
            if job.written:
                raise
            raise _not_written(err) from None
        finally:
            if not job.written and undo is not None:
                undo()
            if job.written and job.data:
                persistence.repair.WROTE.set(True)
            jsonl.lock.unlock(fh)
    if not job.sure:
        _make_sure(repo, job.data, job.until)
    return state
