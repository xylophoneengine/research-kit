"""One writer at a time: the lock of the ledger, and waiting for git."""

from __future__ import annotations

import contextlib
import errno
import importlib
import os
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger import project
from research_kit.scripts.ledger.persistence import jsonl


def move_to_disk(path: Path, data: bytes, new: bool = False) -> None:
    """Writes a file of the move, and does not go on before the disk has it. A `new` one
    never goes over another file: FileExistsError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") if new else path.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


@contextlib.contextmanager
def let_go(fh: BinaryIO) -> Iterator[None]:
    """Holds the lock of the open ledger `fh` while the file is replaced. Windows
    replaces no open file: there the lock is let go first."""
    if ledger.constants.WINDOWS:
        unlock(fh)
        fh.close()
    try:
        yield
    finally:
        if not fh.closed:
            unlock(fh)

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


# ---- the lock and the open file -----------------------------------------------------
class _Held(threading.local):
    """The open files that this thread has locked. The system does not tell a program
    that it waits for itself. Another thread of rk (the viewer has several) is another
    holder: it will let the lock go."""

    def __init__(self) -> None:
        """None yet; Python calls this once in each thread."""
        self.files: list[BinaryIO] = []

    def add(self, fh: BinaryIO) -> None:
        """`fh` is locked now. One that was closed without `unlock` holds nothing."""
        self.files = [*(x for x in self.files if not x.closed), fh]

    def drop(self, fh: BinaryIO) -> None:
        """`fh` is locked no more."""
        self.files = [x for x in self.files if x is not fh]

    def same(self, st: os.stat_result) -> BinaryIO | None:
        """The locked file that has the stat `st`, whatever its name is by now. A drive
        may give every file the number 0 (some network drives on Windows): there size
        and time tell them apart."""
        for fh in self.files:
            if fh.closed:
                continue
            own: os.stat_result = os.fstat(fh.fileno())
            if os.path.samestat(own, st) and (
                st.st_ino
                or (own.st_size, own.st_mtime_ns) == (st.st_size, st.st_mtime_ns)
            ):
                return fh
        return None

_HELD: _Held = _Held()


def try_lock(fh: BinaryIO) -> bool:
    """Exclusive lock on the open ledger; False while another holder has it."""
    if not _system_lock(fh):
        return False
    _HELD.add(fh)
    return True


def _system_lock(fh: BinaryIO) -> bool:
    """`try_lock`, as the system does it.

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
    after LOCK_MAX_S a LedgerError, and at once when this thread has it already."""
    if _HELD.same(os.fstat(fh.fileno())) is not None:
        raise ledger.errors.LedgerError(
            f"rk has the lock of {name} and waits for it: a fault in rk, please report "
            "it with the command that you ran"
        )
    start: float = time.monotonic()
    silent: bool = bool(os.environ.get("RK_HOOK_CALL"))
    while not try_lock(fh):
        waited: float = time.monotonic() - start
        if waited >= LOCK_MAX_S:
            raise ledger.errors.LedgerError(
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
    _HELD.drop(fh)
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
    raise ledger.errors.LedgerError(jsonl.weekly.REPLACED)


@contextlib.contextmanager
def locked(repo: Path) -> Iterator[BinaryIO]:
    """The ledger with its lock taken, for the block; when this thread has the lock
    already, that open file, whose lock stays."""
    held: BinaryIO | None = None
    with contextlib.suppress(FileNotFoundError):  # between the old file and the new
        held = _HELD.same((repo / ledger.constants.LEDGER_REL).stat())
    if held is not None:
        yield held
        return
    with open_ledger(repo) as fh:
        try:
            yield fh
        finally:
            unlock(fh)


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


# ---- git or a sync service replaces the ledger meanwhile ----------------------------
def git_at_work(repo: Path) -> bool:
    """git may be about to replace the ledger. A pull, merge, checkout or rebase first
    decides which files it replaces and does it later: a line written in between is
    lost. git holds index.lock meanwhile, but lets go of it between two steps, so a git
    folder that has just changed (each lock changes it) counts too. Not where pm/ is
    local only, and not in a git hook: that git waits for rk. Never runs git."""
    folder: Path | None = project.place.git_folder(repo)
    if folder is None or "GIT_INDEX_FILE" in os.environ or "GIT_DIR" in os.environ:
        return False
    if not _just_changed(folder) and not os.path.lexists(folder / "index.lock"):
        return False
    try:
        return project.config.read_config(repo)["pm"] != "local"
    except ledger.errors.LedgerError:  # a broken config is refused elsewhere
        return True


def _just_changed(folder: Path) -> bool:
    """Something was made or taken away in the git folder `folder` a moment ago."""
    try:
        return abs(time.time() - folder.stat().st_mtime) < GIT_QUIET_S
    except OSError:
        return False


def _idle_lock(repo: Path) -> bytes:
    """What tells the index.lock of git that lies in `repo` from any other one; b"" for
    none, and while git changes its folder."""
    folder: Path | None = project.place.git_folder(repo)
    if folder is None or _just_changed(folder):
        return b""
    try:
        st: os.stat_result = os.lstat(folder / "index.lock")
    except OSError:
        return b""
    return f"{st.st_ino} {st.st_size} {st.st_mtime_ns}".encode("ascii")


def let_git_finish(repo: Path, until: float) -> bool:
    """Waits while git is at work, until the time `until` (time.monotonic) at most;
    True when it is not. A lock that a killed git left would cost every command that
    time: rk's cache keeps which one was waited for to the end, and that very lock is
    not waited for again. The answer stays False while it lies there."""
    memory: Path | None = jsonl.written.cache_file(repo, "waited", ".txt")
    seen: bytes = b""
    since: float = 0.0
    while git_at_work(repo):
        now: float = time.monotonic()
        there: bytes = _idle_lock(repo)
        if there != seen:
            seen, since = there, now
            if there and memory and _kept(memory) == there:
                return False
        if now >= until:
            # not one that came while rk waited for another
            if seen and memory and now - since >= GIT_MAX_S - 2 * GIT_QUIET_S:
                jsonl.written.write_cache(memory, seen)
            return False
        time.sleep(ledger.constants.WIN_POLL_S)
    return True


def _kept(memory: Path) -> bytes:
    """What the file `memory` of rk's cache holds, b"" for none."""
    try:
        return memory.read_bytes()
    except OSError:
        return b""
