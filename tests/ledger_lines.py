"""The one place where a test writes and reads raw ledger lines, in either form: all in
pm/ledger.jsonl, or one file per week below pm/ledger/ (ledger/core/parts.py).

A line goes in as it is given, without ids or sum unless the test puts them there.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # not an installed
from research_kit.scripts.ledger.core import parts  # noqa: E402

LEDGER: str = "pm/ledger.jsonl"


def _marker(repo: Path) -> parts.Marker | None:
    """The marker of the ledger of `repo`; None when it is in one file."""
    path: Path = repo / LEDGER
    return parts.marker_of(path.read_bytes()) if path.exists() else None


def _add(path: Path, data: bytes) -> None:
    """Appends `data` to the file, which may not be there yet."""
    with path.open("ab") as f:
        f.write(data)


def _week(line: str, before: str) -> str:
    """The week's file of `line`; `before` for a line without a readable time."""
    try:
        return parts.week_name(str(json.loads(line)["ts"]))
    except (ValueError, KeyError, TypeError):
        return before


def append(repo: Path, *lines: str) -> None:
    """Adds `lines` at the end of the ledger, in the form that it has."""
    found: parts.Marker | None = _marker(repo)
    if found is None:
        _add(repo / LEDGER, "".join(x + "\n" for x in lines).encode("utf-8"))
        return
    name: str = parts.week_name("2027-01-01")  # for a first line without a time
    for line in lines:
        name = _week(line, name)
        path: Path = repo / parts.DIR_REL / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(parts.head(found.project, name))
        _add(path, (line + "\n").encode("utf-8"))


def write(repo: Path, lines: Iterable[str], project: str = "") -> None:
    """Makes the ledger of `repo`, which has none yet: in one file, or in weekly files
    for the project id `project`."""
    (repo / LEDGER).parent.mkdir(parents=True, exist_ok=True)
    (repo / LEDGER).write_bytes(parts.marker(project) if project else b"")
    append(repo, *lines)


def _lines(path: Path) -> list[str]:
    """The lines of a file, split at line feeds only: a text may hold U+2028."""
    data: bytes = path.read_bytes().removesuffix(b"\n")
    if not data:
        return []
    return [x.removesuffix(b"\r").decode("utf-8") for x in data.split(b"\n")]


def read(repo: Path) -> list[str]:
    """The lines of the ledger without the first line of each week's file; of weekly
    files in the order of their names, which is that of their dates."""
    if _marker(repo) is None:
        return _lines(repo / LEDGER)
    return [
        line
        for name in sorted(parts.stats(repo))
        for line in _lines(repo / parts.DIR_REL / name)
        if not parts.projects(line.encode("utf-8"))
    ]
