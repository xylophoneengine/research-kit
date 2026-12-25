"""Reading and writing the ledger file, its lock.

A part of the ledger store: __init__.py lists all of them.

`load` reads and `append` writes. A write holds the lock from the read to the last line,
and looks whether git or a sync service has put another file in the ledger's place.
"""

from __future__ import annotations

import errno
import hashlib
import importlib
import json
import os
import re
import sys
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

# Windows locks byte ranges, and such a lock is mandatory: another handle cannot
# read the locked bytes. So the ledger lock is one byte far past any real ledger
# size (load() and the viewer read without the lock), below 2**31 in case the C
# runtime takes a 32-bit offset.
WIN_LOCK_OFFSET: int = 2**31 - 2
LOCK_SAY_S: float = 2.0  # rk then says that it waits for another rk's lock
LOCK_MAX_S: float = 60.0  # and then gives up: the other rk may be stopped
OPEN_TRIES: int = 5  # how often rk opens a ledger that is replaced meanwhile
GIT_MAX_S: float = 5.0  # how long a write waits for git, whose lock may be a dead one
GIT_QUIET_S: float = 0.5  # git is done when its folder has not changed for so long
WROTE_MAX: int = 500  # lines this computer wrote that it can say are gone
REPLACED: str = (
    f"{ledger.constants.LEDGER_REL} was replaced meanwhile (by git or a sync service): "
    "nothing was written; run the command again"
)
# repo -> the traces of the git that this process has waited for last (`_wait_once`)
_WAITED: dict[Path, tuple[int, ...]] = {}


class Repairs:
    """Whether what reads or writes the ledger first repairs double numbers (`mended`,
    `append`), and the receipts of that which the user has yet to be told. It is on
    while rk.py's main runs a command. The process has one, REPAIRS, and no function
    takes it as an argument: `load` has dozens of callers that know nothing of repairs,
    and rk's own threads (the viewer, a hook's lookup) must repair too."""

    def __init__(self) -> None:
        """Off, with nothing to tell."""
        self.on: bool = False
        self._said: list[str] = []

    def start(self) -> bool:
        """Switches it on; False when it was on, for a command within another."""
        first: bool = not self.on
        self.on = True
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


# ---- reading ------------------------------------------------------------------------


def parse(raw: bytes) -> list[core.model.Line]:
    """The lines of a ledger, each entry under the number it has now, in the order of
    their times (`by_time`): the number of a line is its place in the file, and says
    nothing about earlier or later once git has put two computers' lines together."""
    return core.model.by_time(
        core.model.readable(
            raw, core.clashes.renumbered(core.model.numbered_lines(raw))
        )
    )


def files(repo: Path) -> list[Path]:
    """The files that hold the ledger, for those who ask for size and time only: of
    weekly files every one, a sync service's second copies too."""
    main: Path = repo / ledger.constants.LEDGER_REL
    folder: Path = repo / core.parts.DIR_REL
    try:
        return [main, *(folder / name for name in sorted(week_files(repo)))]
    except core.model.LedgerError:  # who reads the ledger says it
        return [main]


def week_files(repo: Path) -> dict[str, tuple[int, int]]:
    """The files of a weekly ledger with their size and time (`core.parts.stats`).
    Refuses a folder that cannot be read, with its path and the reason."""
    try:
        return core.parts.stats(repo)
    except OSError as err:
        raise core.model.LedgerError(
            f"{file_error(err)}: rk cannot read the ledger"
        ) from None


def weekly(repo: Path) -> str | None:
    """The project of a ledger kept in weekly files, None for one in one file. The one
    place that tells the two forms apart: by the marker in pm/ledger.jsonl."""
    return _project(_one_file(repo)[0])


def _project(raw: bytes) -> str | None:
    """As `weekly`, from the bytes of pm/ledger.jsonl."""
    found: core.parts.Marker | None = core.parts.marker_of(raw)
    return None if found is None else found.project


def read_file(repo: Path) -> tuple[bytes, int]:
    """(the ledger as it is at this moment, the time of its last change in ns). Weekly
    files come as one text of the old form, without the lines that do not count."""
    raw, mtime = _one_file(repo)
    if _project(raw) is None:
        return raw, mtime
    rows, changed = core.book.old_form(repo)
    return b"".join(line + b"\n" for _, line in rows), max(mtime, changed)


def _one_file(repo: Path) -> tuple[bytes, int]:
    """(pm/ledger.jsonl, the time of its last change in ns). Refuses one that cannot be
    read, with the path and the reason."""
    try:
        with (repo / ledger.constants.LEDGER_REL).open("rb") as fh:
            # before the bytes: a line written in between then counts as not read yet
            mtime: int = os.fstat(fh.fileno()).st_mtime_ns
            return fh.read(), mtime
    except OSError as err:
        raise core.model.LedgerError(
            f"{file_error(err)}: rk cannot read the ledger"
        ) from None


def _read(repo: Path) -> list[core.model.Line]:
    """The lines of the ledger as it is at this moment (`parse`); those of weekly files
    under the numbers that the index gives them."""
    raw: bytes = _one_file(repo)[0]
    if _project(raw) is None:
        return parse(raw)
    rows, _ = core.book.old_form(repo)
    lines: list[core.model.Line] = parse(b"\n".join(line for _, line in rows))
    return [(rows[n - 1][0], ev) for n, ev in lines]


def read_events(repo: Path) -> list[core.model.Line]:
    """The lines of the ledger, as `parse` gives them; under rk, double numbers are
    repaired first (`mended`). Refuses a ledger with a broken line."""
    try:
        events: list[core.model.Line] = _read(repo)
    except core.model.LedgerError:
        if not _git_at_work(repo):  # a line broken by hand: said at once
            raise
        _wait_once(repo)  # git wrote half a file
        events = _read(repo)
    return _read(repo) if mended(repo, events) else events


def load(repo: Path) -> core.model.State:
    """Every entry of the ledger by its id, to read only: fetched from the index one by
    one, or folded from the lines while the index does not hold the ledger as it is. The
    second way refuses a broken ledger and repairs double numbers."""
    book: core.book.Book | None = core.book.opened(repo)
    return core.model.fold(read_events(repo)) if book is None else book


# ---- repairing a number that two entries have ---------------------------------------


def _mend(
    fh: BinaryIO, raw: bytes, who: str
) -> tuple[bytes, list[str], core.model.State]:
    """Under the ledger's lock: appends the renumber lines the ledger `raw` needs; what
    `repaired` gives. Writes nothing into a ledger that is refused with them too."""
    both, said, state = repaired(raw, who)
    if said:
        write_whole(fh, both[len(raw):])
        os.fsync(fh.fileno())
    return both, said, state


def repaired(
    raw: bytes, who: str = "rk"
) -> tuple[bytes, list[str], core.model.State]:
    """(the ledger `raw` with the renumber lines it needs behind it, by `who`, their
    receipts, its entries). Writes nothing; refuses a ledger with a broken line."""
    new, said = core.clashes.repair_lines(core.model.numbered_lines(raw), who)
    raw += _line_bytes(raw, new)
    return raw, said, core.model.fold(parse(raw))


def repair_double(repo: Path, who: str) -> list[str]:
    """Give each entry a number of its own where two computers used one twice; a
    receipt for each entry that moved. DuplicateId, and nothing written, when a number
    stays double (two add lines with one `line_key`, by hand)."""
    with open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            if _project(raw) is not None:
                return core.book.repair(repo, who)
            _, said, state = _mend(fh, raw, who)
            if said:
                core.status.write_status(repo, state, after_write=True)
        finally:
            unlock(fh)
    return said


def mended(repo: Path, events: list[core.model.Line]) -> bool:
    """Under rk (REPAIRS.on), when `events`, just read, hold a number twice: repairs
    that (REPAIRS keeps the receipts). True: read the ledger again. A ledger that cannot
    be written stays as it is, and the double number is the error it was."""
    ids: list[str] = [str(ev.get("id")) for _, ev in events if ev.get("ev") == "add"]
    if not REPAIRS.on or len(ids) == len(set(ids)):
        return False
    return end_doubles(repo)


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


# ---- what this computer told its user, and what it wrote ----------------------------


def _cache_file(repo: Path, folder: str, suffix: str, more: bytes = b"") -> Path | None:
    """The file in `folder` of rk's cache that is about the ledger of `repo`, a file of
    its own for each `more`; None without a home."""
    cache: Path | None = core.model.cache_folder()
    name: bytes = os.fsencode((repo / ledger.constants.LEDGER_REL).resolve()) + more
    key: str = hashlib.sha256(name).hexdigest()[:16]
    return cache / folder / f"{key}{suffix}" if cache else None


def _write_cache(path: Path, data: bytes) -> None:
    """Replaces a file in rk's cache folder. One that cannot be written stays as it
    is: at worst something is told once more, or not at all."""
    tmp: Path = path.with_suffix(f".{os.getpid()}.tmp")
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return
    try:
        tmp.write_bytes(data)
        core.model.replace_file(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)


def told_file(repo: Path) -> Path | None:
    """The file that keeps what this computer told of the ledger of `repo`; None
    without a home."""
    return _cache_file(repo, "told", ".json")


def told_keys(path: Path) -> list[str]:
    """What the told file `path` holds; [] when it cannot be read."""
    try:
        keys: object = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return []
    return [str(x) for x in keys] if isinstance(keys, list) else []


def keep_told(repo: Path, more: set[str], less: set[str]) -> None:
    """Puts `more` into the told file and takes `less` out."""
    path: Path | None = told_file(repo)
    if path is not None and (more or less):
        keys: list[str] = sorted({*told_keys(path), *more} - less)
        _write_cache(path, json.dumps(keys).encode("ascii"))


def first_line(raw: bytes) -> bytes:
    """The first line of a ledger: the same in every version of it."""
    end: int = raw.find(b"\n")
    return (raw if end < 0 else raw[:end]).strip()


def wrote_file(repo: Path, raw: bytes) -> Path | None:
    """The file with the lines this computer wrote into the ledger `raw`; None without
    a home. A new project at the place of an old one has another first line, and so a
    file of its own."""
    return _cache_file(repo, "wrote", ".jsonl", b"\n" + first_line(raw))


def _wrote(repo: Path, raw: bytes, data: bytes) -> None:
    """Keeps the lines `data`, just written behind the ledger `raw`, and those before
    them, WROTE_MAX in all, for `gone_lines`. Under the ledger's lock."""
    path: Path | None = wrote_file(repo, raw or data)
    if path is None:
        return
    try:
        old: bytes = path.read_bytes()
    except OSError:
        old = b""
    lines: list[bytes] = (old + data.lstrip(b"\n")).splitlines(keepends=True)
    _write_cache(path, b"".join(lines[-WROTE_MAX:]))


def ids_in(lines: list[bytes]) -> str:
    """The entries that ledger lines are about, nine at most."""
    some: re.Pattern[bytes] = re.compile(rb'"id": "([A-Z]+-[0-9]+)"')
    ids: list[str] = list(dict.fromkeys(
        m[1].decode("ascii") for x in lines if (m := some.search(x))
    ))
    more: str = f" and {len(ids) - 9} more" if len(ids) > 9 else ""
    return ", ".join(ids[:9]) + more


# ---- the lock and the open file -----------------------------------------------------


def try_lock(fh: BinaryIO) -> bool:
    """Exclusive lock on the open ledger; False while another holder has it.

    POSIX: flock. Windows: msvcrt.locking of one byte at WIN_LOCK_OFFSET. The
    system frees the lock when its holder exits. Only the error that means busy
    gives False; any other is raised."""
    if not ledger.constants.WINDOWS:
        fcntl: ModuleType = importlib.import_module("fcntl")
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True
    msvcrt: ModuleType = importlib.import_module("msvcrt")
    fh.seek(WIN_LOCK_OFFSET)  # locking() starts at the current position
    try:
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EDEADLK):
            raise
        return False
    return True


def lock(fh: BinaryIO, name: str = ledger.constants.LEDGER_REL) -> None:
    """`try_lock` until it has the lock of `name`. After LOCK_SAY_S one line says that
    rk waits (not under a hook, which reads this output and has its own time limit);
    after LOCK_MAX_S a LedgerError."""
    start: float = time.monotonic()
    silent: bool = bool(os.environ.get("RK_HOOK_CALL"))
    while not try_lock(fh):
        waited: float = time.monotonic() - start
        if waited >= LOCK_MAX_S:
            raise core.model.LedgerError(
                f"another rk has held the lock of {name} for {LOCK_MAX_S:g} s: "
                "nothing was written; end that rk (it may be a stopped one), then run "
                "the command again"
            )
        if waited >= LOCK_SAY_S and not silent:
            silent = True
            print(
                f"rk waits for another rk that is writing to {name} "
                f"({LOCK_MAX_S:g} s at most)",
                file=sys.stderr, flush=True,
            )
        time.sleep(ledger.constants.WIN_POLL_S)


def unlock(fh: BinaryIO) -> None:
    """Release what lock took (the same byte on Windows)."""
    if not ledger.constants.WINDOWS:
        fcntl: ModuleType = importlib.import_module("fcntl")
        fcntl.flock(fh, fcntl.LOCK_UN)
        return
    msvcrt: ModuleType = importlib.import_module("msvcrt")
    fh.seek(WIN_LOCK_OFFSET)
    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def is_file(fh: BinaryIO, path: Path) -> bool:
    """`fh` is the file that has the name `path` now, not one replaced meanwhile."""
    try:
        return os.path.samestat(os.fstat(fh.fileno()), path.stat())
    except FileNotFoundError:
        return False


def open_ledger(repo: Path) -> BinaryIO:
    """The ledger, open to read and to append, with its lock taken; the caller unlocks
    and closes it. git and sync services put a new file in its place, and a line
    written into the old one is lost: so once the lock is there, the open file must
    still be the ledger, else the new one is opened."""

    def existing(name: str, flags: int) -> int:
        """Never makes the file: git may be about to put it there."""
        return os.open(name, flags & ~os.O_CREAT)

    path: Path = repo / ledger.constants.LEDGER_REL
    for _ in range(OPEN_TRIES):
        try:
            fh: BinaryIO = open(path, "ab+", opener=existing)
        except FileNotFoundError:  # between the old file and the new one
            time.sleep(ledger.constants.WIN_POLL_S)
            continue
        try:
            lock(fh)
            if is_file(fh, path):
                return fh
            unlock(fh)
        except BaseException:
            fh.close()
            raise
        fh.close()
    raise core.model.LedgerError(REPLACED)


def write_whole(fh: BinaryIO, data: bytes) -> None:
    """Under the ledger's lock: appends `data` or, when the disk is full, nothing. Half
    a line would stop every later command."""
    fd: int = fh.fileno()  # not fh.write: closing it would try the rest once more
    size: int = os.fstat(fd).st_size
    done: int = 0
    try:
        while done < len(data):
            done += os.write(fd, data[done:])
    except OSError:
        os.ftruncate(fd, size)
        raise


def to_disk(fh: BinaryIO) -> None:
    """After a write: a disk that does not confirm it is a warning, no error."""
    try:
        os.fsync(fh.fileno())
    except OSError as err:
        print(
            "warning: the entry is in the ledger, but the disk did not confirm it "
            f"({err.strerror}); look with rk recent before you log it again",
            file=sys.stderr,
        )


def file_error(err: OSError) -> str:
    """The file and the reason, as a message starts with them."""
    return f"{err.filename or ledger.constants.LEDGER_REL}: {err.strerror or err}"


def index_error(err: Exception) -> str:
    """What the user reads of an error of SQLite, "" for any other error. A command that
    has not loaded sqlite3 cannot have one, and does not load it for this."""
    sqlite: ModuleType | None = sys.modules.get("sqlite3")
    if sqlite is None or not isinstance(err, sqlite.Error):
        return ""
    return (
        f"error: the index: {err}; look with rk recent whether the command logged "
        "something before you run it again. If the error stays, `rk index drop` "
        "removes the index and the next command builds a new one"
    )


def _not_written(err: OSError) -> core.model.LedgerError:
    """The refusal for a file error before the write."""
    return core.model.LedgerError(
        f"{file_error(err)}: nothing was written; put that right, then run the "
        "command again"
    )


# ---- git or a sync service replaces the ledger meanwhile ----------------------------


def _git_at_work(repo: Path) -> bool:
    """git may be about to replace the ledger. A pull, merge, checkout or rebase first
    decides which files it replaces and does it later: a line written in between is
    lost. git holds index.lock meanwhile, but lets go of it between two steps, so a git
    folder that has just changed (each lock changes it) counts too. Not where pm/ is
    local only, and not in a git hook: that git waits for rk. Never runs git."""
    folder: Path | None = core.model.git_folder(repo)
    if folder is None or "GIT_INDEX_FILE" in os.environ or "GIT_DIR" in os.environ:
        return False
    try:
        age_s: float = time.time() - folder.stat().st_mtime
    except OSError:
        return False
    if abs(age_s) >= GIT_QUIET_S and not os.path.lexists(folder / "index.lock"):
        return False
    try:
        return core.config.read_config(repo)["pm"] != "local"
    except core.model.LedgerError:  # a broken config is refused elsewhere
        return True


def let_git_finish(repo: Path, until: float) -> bool:
    """Waits while git is at work, until the time `until` (time.monotonic) at most;
    True when it is not."""
    while _git_at_work(repo):
        if time.monotonic() >= until:
            return False
        time.sleep(ledger.constants.WIN_POLL_S)
    return True


def _git_traces(repo: Path) -> tuple[int, ...]:
    """What a git at work changes: file number, size and time of the last change of its
    folder, of index.lock and of the ledger; zeros for one that is not there."""
    folder: Path = core.model.git_folder(repo) or repo
    out: list[int] = []
    for path in (folder, folder / "index.lock", repo / ledger.constants.LEDGER_REL):
        try:
            st: os.stat_result = path.lstat()
            out += [st.st_ino, st.st_size, st.st_mtime_ns]
        except OSError:
            out += [0, 0, 0]
    return tuple(out)


def _wait_once(repo: Path) -> None:
    """Waits for git before a second read, GIT_MAX_S at most. A killed git leaves its
    lock for ever, so a process waits for it once, and again only when git has changed
    something since (T-715)."""
    traces: tuple[int, ...] = _git_traces(repo)
    if _WAITED.get(repo) != traces:
        let_git_finish(repo, time.monotonic() + GIT_MAX_S)
        _WAITED[repo] = traces


def joined(raw: bytes, own: list[bytes]) -> bytes:
    """The ledger `raw` with the lines `own` behind it."""
    return raw + b"\n" * (not raw.endswith(b"\n")) + b"\n".join(own) + b"\n"


def _fitted(raw: bytes, own: list[bytes]) -> tuple[bytes, list[str], core.model.State]:
    """`repaired` of the ledger `raw` with the lines `own` behind it. Refuses lines
    that do not fit there: the entry they mean is on another branch only, or has
    another number there, which no renumber line explains."""
    both: bytes = joined(raw, own)
    try:
        rows: list[core.model.Line] = core.model.numbered_lines(both)
        at: dict[str, object] = {  # entry -> its number there; None: it moved
            core.model.entry_key(e): e["id"] if e["id"] == now["id"] else None
            for (_, e), (_, now) in zip(rows, core.clashes.renumbered(rows))
            if e.get("ev") == "add"
        }
        for x in own:
            for eid, entry in core.clashes.on_field(json.loads(x)).items():
                if at.get(entry, "") not in (eid, None):
                    raise core.model.LedgerError(REPLACED)
        return repaired(both)
    except core.model.LedgerError:
        raise core.model.LedgerError(REPLACED) from None


def _put_back(repo: Path, data: bytes) -> bool:
    """Writes those lines of `data` that the ledger does not hold, since another file
    was put in its place; False when it holds them all. An entry whose number is taken
    there gets another one (REPAIRS keeps the receipt). LedgerError, and nothing
    written, when the lines do not fit there (`_fitted`)."""
    with open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            lines: list[bytes] = [x for x in data.split(b"\n") if x]
            weeks: bool = _project(raw) is not None
            if weeks != (core.parts.sum_fits(lines[0]) is not None):
                raise core.model.LedgerError(REPLACED)  # by one of the other form
            if weeks:
                return core.book.put_back(repo, lines)
            own: list[bytes] = [x for x in lines if x not in raw]
            if not own:
                return False
            both, said, state = _fitted(raw, own)
            write_whole(fh, both[len(raw):])
            REPAIRS.keep(said)
            to_disk(fh)
            core.status.write_status(repo, state, after_write=True)
        finally:
            unlock(fh)
    return True


def _make_sure(repo: Path, data: bytes, until: float) -> None:
    """After a write while git was at work, or into a file that was replaced: the lines
    `data` are in the ledger once git is done, or one line says that rk cannot tell."""
    try:
        for _ in range(OPEN_TRIES):
            done: bool = let_git_finish(repo, until)
            if not _put_back(repo, data) and done:
                return
            if not done:
                break
    except (OSError, core.model.LedgerError):
        pass
    ids: str = ids_in(data.split(b"\n"))
    print(
        "warning: git or a sync service was still at work on "
        f"{ledger.constants.LEDGER_REL}, so rk "
        f"cannot make sure that what it wrote on {ids} stays in it: when git is done, "
        f"look with rk show {ids.split(',')[0]}, and run the command again if it is "
        "missing",
        file=sys.stderr,
    )


# ---- the new lines ------------------------------------------------------------------


def _line_bytes(raw: bytes, new: list[core.model.Event]) -> bytes:
    """What to write behind the ledger `raw` for the lines `new`."""
    data: bytes = "".join(json.dumps(e) + "\n" for e in new).encode("ascii")
    return b"\n" + data if data and raw and not raw.endswith(b"\n") else data


def _say_on(
    new: list[core.model.Event], state: core.model.State, rows: list[core.model.Line]
) -> None:
    """Puts `on` into the lines `new`, about to be written: which entry each id in
    them means (not the one an add makes). `state` is the ledger `rows` folded."""
    made: dict[str, core.model.Event] = {
        str(ev["id"]): ev for ev in new if ev["ev"] == "add"
    }
    by_line: dict[int, core.model.Event] = dict(rows)
    for ev in new:
        on: dict[str, str] = {
            x: core.model.entry_key(made.get(x) or by_line[state[x].lines[0]])
            for x in core.clashes.named_ids(ev)
            if made.get(x) is not ev and (x in made or x in state)
        }
        if on:
            ev["on"] = on


def dated(
    new: list[core.model.Event], state: core.model.State,
    is_there: Callable[[core.model.Event], bool],
) -> None:
    """Sees to it that each line of `new`, about to be written, counts (D-656): not
    dated before the last change of its entry in `state` (a clock that is behind,
    `by_time`), and a second later while the ledger has the same line already
    (`is_there`; `numbered_lines` takes one of two)."""
    latest: dict[object, object] = {}  # id -> ts of its last line in `new`
    done: list[bytes] = []
    for ev in new:
        eid: str = str(ev["id"])
        known: object = latest.get(eid, state[eid].updated if eid in state else "")
        at: float | None = core.model.time_of(ev)
        if at is not None and at < (core.model.time_of({"ts": known}) or 0.0):
            ev["ts"] = known
        while (line := json.dumps(ev).encode("ascii")) in done or is_there(ev):
            if at is None:
                break
            ev["ts"] = (
                datetime.fromisoformat(str(ev["ts"])) + timedelta(seconds=1)
            ).isoformat()
        done.append(line)
        latest[eid] = ev["ts"]


# ---- writing ------------------------------------------------------------------------


class _Write:
    """One call of `append`: what it has read, and how far it is."""

    def __init__(self, repo: Path) -> None:
        """Reads nothing yet; the time it may wait for git runs from here."""
        self.repo: Path = repo
        self.path: Path = repo / ledger.constants.LEDGER_REL
        self.until: float = time.monotonic() + GIT_MAX_S
        self.raw: bytes = b""  # the ledger as it was read
        self.rows: list[core.model.Line] = []  # its lines
        self.weeks: core.book.Book | None = None  # the entries of weekly files
        self.data: bytes = b""  # the new lines
        self.written: bool = False  # from then on nothing is undone
        self.sure: bool = True  # the lines are in the file that is the ledger

    def lock(self) -> BinaryIO:
        """The ledger with its lock taken; refuses a repo without one."""
        # it may have written half of the file so far
        let_git_finish(self.repo, self.until)
        if not self.path.is_file():
            raise core.model.LedgerError(
                f"no {ledger.constants.LEDGER_REL} in {self.repo}; run rk init"
            )
        return open_ledger(self.repo)

    def read(self, fh: BinaryIO) -> core.model.State:
        """The entries of the ledger; under rk, double numbers are repaired first."""
        fh.seek(0)
        self.raw = fh.read()
        if _project(self.raw) is not None:
            self.weeks = core.book.current(self.repo)
            return self.weeks
        try:
            return self._fold()
        except core.model.DuplicateId:
            if not REPAIRS.on:
                raise
            self.raw, said, _ = _mend(fh, self.raw, "rk")
            REPAIRS.keep(said)
            return self._fold()

    def _fold(self) -> core.model.State:
        """The entries of `raw`; keeps its lines in `rows`."""
        self.rows = core.model.numbered_lines(self.raw)
        return core.model.fold(
            core.model.readable(self.raw, core.clashes.renumbered(self.rows))
        )

    def write(
        self, fh: BinaryIO, new: list[core.model.Event], state: core.model.State
    ) -> core.model.State:
        """Appends the lines `new` to the ledger, whose entries are `state`; the entries
        after it. Refuses, and writes nothing, when a line does not fit."""
        if self.weeks is not None:
            return self._write_weeks(fh, new, self.weeks)
        for ev in new:
            core.model.refuse_half(ev)
        _say_on(new, state, self.rows)
        dated(new, state, lambda ev: json.dumps(ev).encode("ascii") in self.raw)
        self.data = _line_bytes(self.raw, new)
        after: core.model.State = core.model.fold(parse(self.raw + self.data))
        if not ledger.constants.WINDOWS:  # there git waits: it replaces no open file
            let_git_finish(self.repo, self.until)  # it may have begun since
        if is_file(fh, self.path):
            write_whole(fh, self.data)
            self.written = True
            to_disk(fh)
            core.status.write_status(self.repo, after, after_write=True)
        else:  # replaced since it was read: `build` does not run twice
            _put_back(self.repo, self.data)
            self.written = True
        if REPAIRS.on:  # under rk, which tells when they are gone (`_untold_gone`)
            _wrote(self.repo, self.raw, self.data)
        self.sure = is_file(fh, self.path) and not _git_at_work(self.repo)
        return after

    def _write_weeks(
        self, fh: BinaryIO, new: list[core.model.Event], before: core.book.Book
    ) -> core.model.State:
        """As `write`, into weekly files; `fh` is the marker and holds the lock."""
        lines, after = core.book.ready(before, new)
        self.data = b"\n".join(lines) + b"\n"
        if not ledger.constants.WINDOWS:
            let_git_finish(self.repo, self.until)
        if not is_file(fh, self.path):  # and with it, perhaps, the form of the ledger
            raise core.model.LedgerError(REPLACED)
        stays: bool = core.book.write_lines(self.repo, lines)
        self.written = True
        self.sure = stays and not _git_at_work(self.repo)
        return core.book.reopened(self.repo, before, after)


def append(
    repo: Path,
    build: Callable[[core.model.State], list[core.model.Event]],
    undo: Callable[[], None] | None = None,
) -> core.model.State:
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
        if isinstance(err, OSError):
            raise _not_written(err) from None
        raise
    with fh:
        try:
            state: core.model.State = job.read(fh)
            new: list[core.model.Event] = build(state)
            if new:
                state = job.write(fh, new, state)
            else:
                job.written = True  # nothing to write, nothing to undo
                core.status.write_status(repo, state)
        except OSError as err:
            if job.written:
                raise
            raise _not_written(err) from None
        finally:
            if not job.written and undo is not None:
                undo()
            unlock(fh)
    if not job.sure:
        _make_sure(repo, job.data, job.until)
    return state
