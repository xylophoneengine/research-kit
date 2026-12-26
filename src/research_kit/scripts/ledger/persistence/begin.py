"""A new ledger begins: its marker and its folder."""

from __future__ import annotations

import contextlib
import secrets
from datetime import datetime
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import project
from research_kit.scripts.ledger.persistence import jsonl

AGAIN: str = f"the move was not made, the ledger is still {jsonl.weekly.FILE}"


def marker_beside(
    repo: Path, project_id: str, form: int = jsonl.weekly.FORM
) -> Path:
    """The marker, written into the side folder."""
    side: Path = repo / jsonl.weekly.SIDE_REL / jsonl.weekly.FILE
    jsonl.lock.move_to_disk(side, jsonl.weekly.marker(project_id, form))
    return side


def put_file(repo: Path, side: Path) -> None:
    """Puts the file `side` of the side folder in the place of pm/ledger.jsonl, whatever
    is there, in one step; the folder goes when nothing else is in it."""
    project.place.replace_file(side, repo / jsonl.weekly.FILE)
    with contextlib.suppress(OSError):
        side.parent.rmdir()
        side.parent.parent.rmdir()


def put_marker(repo: Path, project_id: str, form: int = jsonl.weekly.FORM) -> None:
    """Puts the marker in the place of pm/ledger.jsonl."""
    put_file(repo, marker_beside(repo, project_id, form))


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
