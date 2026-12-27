"""Second copies of a week's file are found, joined and put aside."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import persistence, project
from research_kit.scripts.ledger.persistence import importing, jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

SETTLE_S: float = 3.0  # a file that changed later than this may still be written


def copy_fault(copy: bytes, err: str) -> str:
    """The error `err` of the second file `copy` in words that do not take it for the
    ledger."""
    why: str = err.removeprefix(ledger.constants.LEDGER_REL).removesuffix(
        f"; {ledger.errors.fix_hint()}"
    )
    why = re.sub(r"^:(\d+): ", r"line \1: ", why).lstrip(": ")
    last: int = copy.count(b"\n") + 1
    if why == f"line {last}: not a JSON line":  # no line end behind it either
        return "its last line is not finished"
    return why


def quoted(path: Path) -> str:
    """The file's name for a message, on one line whatever is in it."""
    return json.dumps(path.name, ensure_ascii=False)


def put_aside(repo: Path, copy: Path) -> str:
    """Moves a joined file to COPIES_REL, never over another one; where it is now."""
    folder: Path = repo / jsonl.weekly.COPIES_REL
    try:
        folder.mkdir(parents=True, exist_ok=True)
        to: Path = _free_file(folder, copy.name)
        try:
            project.place.replace_file(copy, to)
        except OSError:
            to.unlink()  # our empty file, not a joined one
            raise
    except OSError as err:
        return f"which could not be moved and stays in pm/ ({err.strerror})"
    return f"now in {jsonl.weekly.COPIES_REL}/"


def _free_file(folder: Path, name: str) -> Path:
    """A new, empty file in `folder`, so that its name is ours: `name`, else with a
    number from 2 behind it."""
    to: Path = folder / name
    n: int = 1
    while True:
        try:
            to.open("xb").close()
            return to
        except FileExistsError:
            n += 1
            to = folder / f"{name}.{n}"


def second_files(repo: Path) -> list[Path]:
    """The files in pm/ whose names say they may be a second version of the ledger:
    Dropbox, iCloud, OneDrive, Google Drive, Syncthing and others all keep the start
    and the end of the name. What is in them decides (`own_lines`)."""
    file: Path = repo / ledger.constants.LEDGER_REL
    try:
        with os.scandir(file.parent) as found:
            return sorted(
                file.parent / x.name for x in found
                if x.name.startswith(file.stem) and x.name.endswith(file.suffix)
                and x.name != file.name and x.is_file(follow_symlinks=False)
            )
    except OSError:
        return []


# ---- weekly files: joining a second file --------------------------------------------
def split(repo: Path) -> Path | None:
    """The marker alone in its place again, when git has put the lines of a computer
    with an older rk around it; the file that now has those lines, else None. While git
    is still at work nothing is done: it may have written half of the file."""
    path: Path = repo / ledger.constants.LEDGER_REL
    project_id: str = jsonl.weekly.weekly(repo)
    if not jsonl.weekly.lines_in(path.read_bytes()):
        return None
    if not jsonl.lock.let_git_finish(repo, time.monotonic() + jsonl.lock.GIT_MAX_S):
        return None
    jsonl.weekly.form_of(repo)  # refuses a newer one
    return v0_3_9_to_v0_3_10.late.set_apart(repo, project_id)


def _copies(repo: Path) -> list[Path]:
    """The files that may hold lines of a weekly ledger and are no week's: second copies
    below pm/ledger/, and those beside the marker, which a computer with an older rk or
    `split` left there."""
    folder: Path = repo / ledger.constants.DIR_REL
    return [
        *(folder / x for x in sorted(jsonl.weekly.week_files(repo))
          if not jsonl.weekly.WEEK_RE.fullmatch(x)),
        *second_files(repo),
    ]  # fmt: skip


def _read(copy: Path) -> tuple[os.stat_result | None, bytes]:
    """The state and the bytes of `copy`; no state when it is gone: another command was
    faster, has joined it and moved it away."""
    try:
        return copy.stat(), copy.read_bytes()
    except FileNotFoundError:
        return None, b""


def join_weekly(repo: Path, copy: Path) -> tuple[str, str]:
    """Joins one second file: (its receipt, why it or some of its lines are left alone);
    ("", "") when there is nothing to say. First the lines are on the disk in the files
    of their weeks, then the copy is moved. A copy whose lines are all here goes without
    a word; one of another project stays, one that a newer rk wrote, and one with a line
    that does not fit: the entry of that line may still be on its way."""
    with jsonl.lock.open_ledger(repo) as fh:
        try:
            project_id: str = jsonl.weekly.weekly(repo)
            was, data = _read(copy)
            if was is None or not data.strip():
                return "", ""
            if other := _not_ours(repo, project_id, data):
                # below pm/ledger/ it is named with the files that are not read
                return "", other if copy.parent == repo / "pm" else ""
            jsonl.weekly.form_of(repo)  # refuses a newer one: `take_in` has no index
            try:
                taken: importing.lines.Taken = importing.lines.take_in(
                    repo, project_id, data
                )
            except importing.lines.Replaced:  # the next command tries again
                raise
            except ledger.errors.LedgerError as err:
                return "", copy_fault(data, str(err))
            why: str = ""
            again: bool = False
            where: str = (
                "which changed or went away meanwhile: the next rk command looks again"
            )
            if _is_as_it_was(copy, was):
                # what was not taken in is told by it, once, when no line is new
                why = _not_taken(taken) if taken.misfits else ""
                again = not taken.new and (bool(why) or _is_known(repo, data))
                where = "which stays there" if why else put_aside(repo, copy)
            elif not taken.new:
                return "", ""
        finally:
            jsonl.lock.unlock(fh)
    if taken.edited:
        _not_gone(repo, copy)
    if taken.new:
        show_new(repo)
    if again or not taken.new and not taken.edited:
        return "", why
    return f"{_receipt(repo, copy, taken)}, {where}", why


def _not_ours(repo: Path, project_id: str, data: bytes) -> str:
    """Why the second file `data` is not joined to the ledger of `project_id`, whatever
    its lines are; "" for one that is."""
    try:
        ours: bool = jsonl.weekly.is_ours(repo, project_id, data)
    except jsonl.weekly.Unreadable:
        raise
    except ledger.errors.LedgerError as err:  # a newer rk wrote it
        return str(err)
    return "" if ours else "it may be another project's"


def _is_as_it_was(copy: Path, was: os.stat_result) -> bool:
    """Nobody has changed the file `copy` since `was`, or taken it away."""
    try:
        now: os.stat_result = copy.stat()
    except OSError:
        return False
    return (was.st_size, was.st_mtime_ns) == (now.st_size, now.st_mtime_ns)


def _is_known(repo: Path, data: bytes) -> bool:
    """A file with these bytes was put aside before: the service has brought it back."""
    folder: Path = repo / jsonl.weekly.COPIES_REL
    return folder.is_dir() and any(
        x.is_file() and x.stat().st_size == len(data) and x.read_bytes() == data
        for x in folder.iterdir()
    )


def _not_gone(repo: Path, copy: Path) -> None:
    """A line that was not taken in is not one that is gone, though it stood in the
    `copy` when the index was filled."""
    folder: Path = repo / ledger.constants.DIR_REL
    if folder in copy.parents:
        name: str = copy.relative_to(folder).as_posix()
        with contextlib.suppress(ledger.errors.LedgerError):
            with contextlib.closing(persistence.reading.open_index(repo)) as con:
                con.commit()
                con.execute("DELETE FROM gone WHERE part = ?", (name,))


def show_new(repo: Path) -> None:
    """pm/STATUS.md with the lines that were taken in. Not while two entries have one
    number: the command that comes next settles that."""
    with contextlib.suppress(ledger.errors.LedgerError, OSError):
        with jsonl.lock.locked(repo):
            persistence.status_file.write_status(
                repo, persistence.reading.load(repo), after_write=True
            )


def _receipt(repo: Path, copy: Path, taken: importing.lines.Taken) -> str:
    """What the user reads of a copy that was joined."""
    rel: str = copy.relative_to(repo).as_posix()
    return f"another computer wrote at the same time: {told_of(taken)} from {rel}"


def told_of(taken: importing.lines.Taken) -> str:
    """How many lines were taken in, about which entries, and what was not."""
    n: int = len(taken.new)
    said: str = f"{n} line{'s' * (n != 1)} joined"
    said += f" ({jsonl.written.ids_in(taken.new)})" * bool(n)
    if taken.edited or taken.misfits:
        said += f", {_not_taken(taken)}"
    if taken.anew:
        said += f", {_listed(taken.anew)}"
    return said + f", {taken.unread} that cannot be read" * bool(taken.unread)


def _not_taken(taken: importing.lines.Taken) -> str:
    """How many lines were not taken in, and why."""
    said: list[str] = []
    if taken.edited:
        said.append(
            f"{len(taken.edited)} not, as the entry has another text here, which "
            f"counts [{_listed(taken.edited)}]"
        )
    if n := len(taken.misfits):
        fit: str = "line does not fit" if n == 1 else "lines do not fit"
        said.append(f"{n} {fit} [{_listed(taken.misfits)}]")
    return ", ".join(said)


def _listed(said: list[str]) -> str:
    """The first five of `said`, and how many more there are."""
    return "; ".join(said[:5]) + f"; and {len(said) - 5} more" * (len(said) > 5)


# ---- every second file, before a command ---------------------------------------------
def join_copies(repo: Path, by_hook: bool = False) -> list[str]:
    """Joins every second ledger file that has lines of its own; a receipt for each.
    rk's main calls it before a command, never under the ledger's lock. What the user
    should read, a file that is left alone too, waits in the told file (LATER) until a
    command or a hook has shown it. `by_hook`: a hook runs the command. It writes
    nothing: the copies are read where they are."""
    try:
        jsonl.weekly.weekly(repo)
        if by_hook:
            return []
        apart: Path | None = split(repo)
        copies: list[Path] = _copies(repo)
    except (
        OSError,
        ledger.errors.LedgerError,
    ):  # the command itself says what is wrong
        return []
    said: list[str] = []
    more: set[str] = set()
    path: Path | None = importing.notices.told_file(repo)
    kept: set[str] = set(importing.notices.told_keys(path)) if path else set()
    waits: set[str] = set()
    for copy in copies:
        try:
            st: os.stat_result = copy.stat()
            age_s: list[float] = [time.time() - t for t in (st.st_mtime, st.st_ctime)]
            if copy != apart and any(0 <= x < SETTLE_S for x in age_s):
                continue
            state: str = _state_of(repo, copy, st)
            if state in kept:
                waits.add(state)
                continue
            receipt, why = join_weekly(repo, copy)
        except OSError:  # it is gone, or the ledger cannot be written
            continue
        except importing.lines.Replaced as err:  # as below, but some lines came in
            if err.told:
                said.append(
                    f"{quoted(copy)}: {err.told}; the next rk command joins the rest"
                )
                more.add(importing.notices.LATER + said[-1])
            break
        except ledger.errors.LedgerError:  # it is busy: the next command tries again
            break
        said += [receipt] * bool(receipt)
        more |= _notices(copy, st, receipt, why, kept)
        # a copy that stays is tried again when something has changed
        waits |= {state} if os.path.exists(copy) else set()
    over: set[str] = {k for k in kept if k.startswith(importing.notices.WAITS)} - waits
    importing.notices.keep_told(repo, (more | waits) - kept, over)
    return said


def _notices(
    copy: Path, st: os.stat_result, receipt: str, why: str, kept: set[str]
) -> set[str]:
    """What the told file gets for a `copy` that was joined (`receipt`) or left alone
    (`why`, told once)."""
    out: set[str] = {importing.notices.LATER + receipt} if receipt else set()
    if why:
        left: str = f"left {copy.name} {st.st_size} {st.st_mtime_ns}: {why}"
        text: str = f"{quoted(copy)} in pm/ was not joined to the ledger: {why}"
        out.add(left)
        if not receipt and left not in kept:
            out.add(importing.notices.LATER + text)
    return out


def _state_of(repo: Path, copy: Path, st: os.stat_result) -> str:
    """The key in the told file of a `copy` that stays: another one once the copy, a
    weekly file or rk itself has changed. Until then reading it again, up to seconds
    for each command, would end as before. A program may set the time of the last
    change back, but not st_ctime."""
    now: tuple[object, ...] = (
        ledger.errors.kit_version(), st.st_size, st.st_mtime_ns, st.st_ctime_ns,
        sorted(jsonl.weekly.week_files(repo).items()),
    )
    digest: str = hashlib.sha256(repr(now).encode("ascii", "replace")).hexdigest()
    return f"{importing.notices.WAITS}{copy.name} {digest[:16]}"


def left_files(repo: Path) -> list[str]:
    """For rk doctor: each second file that is still there, and why."""
    project_id: str = jsonl.weekly.weekly(repo)
    return [f"{quoted(x)}: {_why_left(repo, project_id, x)}" for x in _copies(repo)]


def _why_left(repo: Path, project_id: str, copy: Path) -> str:
    """Why the second file `copy` is still there."""
    try:
        data: bytes = copy.read_bytes()
    except OSError as err:
        return f"it cannot be read ({err.strerror})"
    return _not_ours(repo, project_id, data) or (
        "a command joins the lines that fit; the others wait until it or the ledger "
        "changes"
    )


# ---- a ledger that is in weekly files, but not whole --------------------------------
def _only_project(repo: Path) -> str:
    """The project of the weekly files; refuses those of none or of several."""
    found: set[str] = jsonl.weekly.named_projects(repo)
    if len(found) != 1:
        raise ledger.errors.LedgerError(
            f"the files in {jsonl.weekly.FOLDER}/ name {len(found)} projects "
            f"({', '.join(sorted(found)) or 'none'}): move those that do not belong "
            "here away, then run rk migrate again. Nothing was written"
        )
    return found.pop()


def put_lost_marker(repo: Path) -> list[str]:
    """Where pm/ledger.jsonl is missing or empty beside weekly files: its line again,
    with the form that they say; a receipt, [] when there was nothing to do."""
    path: Path = repo / jsonl.weekly.FILE
    if path.is_file() and (
        path.read_bytes().strip() or not jsonl.weekly.week_files(repo)
    ):
        return []  # an empty file alone is an old ledger without an entry
    form: int = jsonl.weekly.form_of(repo) or jsonl.weekly.FORM
    said: str = f"{jsonl.weekly.FILE} has its one line again"
    late: Path | None = persistence.begin.put_marker(repo, _only_project(repo), form)
    if late is None:
        return [f"{said}; the ledger is as it was"]
    return [said, *(x for x in join_weekly(repo, late) if x)]


def make_whole(repo: Path) -> list[str]:
    """Takes over what lies beside the weekly files: second copies, or the old ledger in
    the place of the marker; what it did, line by line."""
    raw: bytes = (repo / jsonl.weekly.FILE).read_bytes()
    if jsonl.weekly.marker_of(raw) is None:
        jsonl.weekly.refuse_foreign(repo, raw)
        return v0_3_9_to_v0_3_10.late.join_apart(repo, _only_project(repo))
    jsonl.weekly.weekly(repo)  # refuses when the files are missing or another's
    return join_copies(repo) or [
        f"the ledger is in weekly files already, in {jsonl.weekly.FOLDER}/; "
        "nothing to do"
    ]
