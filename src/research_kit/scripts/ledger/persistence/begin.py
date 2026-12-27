"""A new ledger begins: its marker and its folder."""

from __future__ import annotations

import contextlib
import secrets
import time
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import project
from research_kit.scripts.ledger.persistence import jsonl

AGAIN: str = f"the move was not made, the ledger is still {jsonl.weekly.FILE}"


def _beside(repo: Path, mark: bytes) -> Path:
    """The marker `mark` as a new file beside pm/ledger.jsonl, under a name that no
    other file has, so that the old ledger can get that name."""
    while True:
        beside: Path = project.place.free(repo / "pm", "ledger-", ".jsonl")
        # taken meanwhile, as on Windows, where the lock is gone by now: the next name
        with contextlib.suppress(FileExistsError):
            jsonl.lock.move_to_disk(beside, mark, new=True)
            return beside


def _change_places(beside: Path, path: Path, mark: bytes) -> bool:
    """The marker `beside` and the file `path` change places, whatever `path` is by
    now. Where the system cannot do that in one step, `path` is away for a moment; False
    when another program has put a new file there meanwhile, which stays as it is."""
    if project.place.swap(beside, path):
        return True
    try:
        project.place.replace_file(path, beside)
    except FileNotFoundError:
        beside.unlink()
    try:
        jsonl.lock.move_to_disk(path, mark, new=True)
    except FileExistsError:
        return False
    return True


def _drop_side(repo: Path, mark: bytes) -> None:
    """Takes the marker of a move out of the side folder; the folder goes when nothing
    else is in it."""
    side: Path = repo / jsonl.weekly.SIDE_REL
    copy: Path = side / jsonl.weekly.FILE
    with contextlib.suppress(OSError):
        if copy.read_bytes() == mark:
            copy.unlink()
    with contextlib.suppress(OSError):
        copy.parent.rmdir()
        side.rmdir()


def put_marker(
    repo: Path, project_id: str, form: int = jsonl.weekly.FORM
) -> Path | None:
    """Puts the marker in the place of pm/ledger.jsonl. The file that stood there at
    that very moment, maybe a new one of git, is never written over: it has the new name
    returned, where the next command finds it too, whatever stops the steps
    (`importing.copies.join_copies`). None when there was no file or an empty one, which
    goes, but only when git is done: it makes a file first and writes into it later."""
    mark: bytes = jsonl.weekly.marker(project_id, form)
    beside: Path = _beside(repo, mark)
    while not _change_places(beside, repo / jsonl.weekly.FILE, mark):
        beside = _beside(repo, mark)
    _drop_side(repo, mark)
    if not beside.is_file():
        return None
    until: float = time.monotonic() + jsonl.lock.GIT_MAX_S
    done: bool = jsonl.lock.let_git_finish(repo, until)
    if beside.read_bytes().strip():
        return beside
    if done:
        beside.unlink()
    return None


def put_folder(repo: Path) -> None:
    """Moves the weekly files from the side folder to their place."""
    there: Path = repo / jsonl.weekly.FOLDER
    if there.is_dir():  # empty, else `refuse_leftovers` has stopped the move
        (there / jsonl.weekly.FINDER_FILE).unlink(missing_ok=True)
        there.rmdir()
    project.place.replace_file(
        repo / jsonl.weekly.SIDE_REL / jsonl.weekly.FOLDER, there
    )


def refuse_leftovers(repo: Path) -> None:
    """Refuses a pm/ledger/ that holds something else, before anything is written."""
    there: Path = repo / jsonl.weekly.FOLDER
    if there.is_dir() and jsonl.weekly.strangers(there):
        raise ledger.errors.LedgerError(
            f"{jsonl.weekly.FOLDER}/ holds files that are not the ledger's: move it "
            "away, then run "
            f"rk migrate again; {AGAIN}"
        )


def begin(repo: Path) -> str:
    """Weekly files for a project that has no entry yet: this week's file with its first
    line, then the marker, since a marker alone would say that the files are lost."""
    refuse_leftovers(repo)
    project_id: str = secrets.token_hex(8)
    name: str = jsonl.weekly.week_name(datetime.now().astimezone().isoformat())
    jsonl.lock.move_to_disk(
        repo / jsonl.weekly.SIDE_REL / jsonl.weekly.FOLDER / name,
        jsonl.weekly.head(project_id, name),
    )
    if not (repo / jsonl.weekly.FILE).is_file():
        put_folder(repo)
        put_marker(repo, project_id)
    else:
        with jsonl.lock.open_ledger(repo) as fh:
            fh.seek(0)
            if fh.read().strip():  # an older rk was faster
                raise ledger.errors.LedgerError(jsonl.weekly.REPLACED)
            with jsonl.lock.let_go(fh):
                put_folder(repo)
                put_marker(repo, project_id)
    return f"no entry yet; the ledger begins with {jsonl.weekly.FOLDER}/{name}"
