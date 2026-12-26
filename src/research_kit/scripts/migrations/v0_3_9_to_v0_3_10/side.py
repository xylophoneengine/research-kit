"""The folder beside the ledger in which a move is prepared."""

from __future__ import annotations

import contextlib
import os
from datetime import datetime
from itertools import count
from pathlib import Path

from research_kit.scripts.ledger import project
from research_kit.scripts.ledger.persistence import jsonl, sqlite


# ---- files --------------------------------------------------------------------------
def _stamp() -> str:
    """The time now, for the name of a file."""
    return f"{datetime.now():%Y%m%d-%H%M%S}"


def free(folder: Path, start: str, end: str = "") -> Path:
    """A path in `folder`, which is made, that nothing has yet: `start`, the time and
    `end`, with a number when there is one of this second."""
    folder.mkdir(parents=True, exist_ok=True)
    name: str = f"{start}{_stamp()}"
    return next(
        x for n in count(1)
        if not os.path.lexists(x := folder / f"{name}{f'-{n}' * (n > 1)}{end}")
    )


def rel(repo: Path, path: Path) -> str:
    """`path` as a message names it."""
    return path.relative_to(repo).as_posix()


def drop_index(side: Path) -> None:
    """Takes away the index that `_compare` has made for the side folder, file by file:
    only those that rk makes there."""
    folder: Path = sqlite.database.index_dir(side)
    for name in _index_names():
        (folder / name).unlink(missing_ok=True)
    with contextlib.suppress(OSError):
        folder.rmdir()


def _index_names() -> tuple[str, ...]:
    """The files that rk makes in the folder of an index."""
    main: str = sqlite.database.INDEX_FILE
    return (
        main, f"{main}-wal", f"{main}-shm", sqlite.database.SOUND_FILE,
        sqlite.database.MEND_FILE, sqlite.database.IGNORE_FILE,
    )


def clear_side(repo: Path) -> list[str]:
    """Puts the side folder that a broken-off move has left into pm/backups/, as it is,
    since it may hold a ledger; a receipt. Only once the ledger itself is whole."""
    side: Path = repo / jsonl.weekly.SIDE_REL
    if side.is_symlink() or not side.is_dir():
        return []
    drop_index(side)
    to: Path = free(repo / jsonl.weekly.BACKUP_REL, "unfinished-")
    project.place.replace_file(side, to)
    return [
        "a move of the ledger was broken off; what it left beside the ledger is in "
        f"{rel(repo, to)}/ now; rk does not read it"
    ]
