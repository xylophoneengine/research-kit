"""The one place where a test writes and reads raw ledger lines, in either form: all in
pm/ledger.jsonl, or one file per week below pm/ledger/
(ledger/persistence/jsonl/weekly.py). A suite
that imports it also notices a file that a test leaves open (`_left`).

A line goes in as it is given, without ids or sum unless the test puts them there.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import ModuleType, TracebackType
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))  # not an installed
from research_kit.scripts import ledger, rk
from research_kit.scripts.ledger import core, persistence
from research_kit.scripts.ledger.persistence import jsonl, sqlite

LEDGER: str = "pm/ledger.jsonl"


# ---- a test leaves no file open -----------------------------------------------------


def _open_below(folder: Path) -> list[str]:
    """What this process has open below `folder`; [] on Windows, which itself refuses to
    remove such a file."""
    if sys.platform == "win32":
        return []
    import fcntl  # Windows has none

    found: list[str] = []
    for fd in os.listdir("/dev/fd"):
        try:
            if sys.platform == "darwin":
                name: bytes = fcntl.fcntl(int(fd), fcntl.F_GETPATH, b"\0" * 1024)
                found.append(os.fsdecode(name.rstrip(b"\0")))
            else:
                found.append(os.readlink(f"/dev/fd/{fd}"))
        except OSError:  # a pipe, or the listing itself
            pass
    return [x for x in found if Path(x).is_relative_to(folder)]


_leave: Callable[..., None] = tempfile.TemporaryDirectory.__exit__


def _left(
    d: tempfile.TemporaryDirectory[str], kind: type[BaseException] | None,
    err: BaseException | None, trace: TracebackType | None,
) -> None:
    """Removes the folder; an error when a file in it is still open, as on Windows. Not
    for a test that failed: its own error counts, and holds what the test had open."""
    still: list[str] = [] if err else _open_below(Path(d.name).resolve())
    _leave(d, kind, err, trace)
    assert not still, f"still open, so Windows does not remove it: {still}"


# for every suite that imports this file, whichever of its helpers makes the folder
mock.patch.object(tempfile.TemporaryDirectory, "__exit__", _left).start()


def _careful(real: Callable[..., None]) -> Callable[..., None]:
    """`real`, which moves or deletes the paths it gets, with the error of Windows for
    one that is open."""

    def run(*paths: Path | str, **kw: bool) -> None:
        """Looks at each path first."""
        for path in map(Path, paths):
            if _open_below(path.parent.resolve() / path.name):
                raise PermissionError(13, "Access is denied", str(path))
        real(*paths, **kw)

    return run


@contextlib.contextmanager
def open_files_stay() -> Iterator[None]:
    """As on Windows: nothing deletes, moves or replaces a file that this process has
    open, nor a folder with one in it, and rk takes its Windows paths, with a lock that
    is always free. On Windows itself everything stays as it is."""
    if sys.platform == "win32":
        yield
        return
    msvcrt: ModuleType = ModuleType("msvcrt")
    vars(msvcrt).update(LK_NBLCK=2, LK_UNLCK=0, locking=lambda *_: None)
    with mock.patch.object(os, "replace", _careful(os.replace)), \
            mock.patch.object(os, "rename", _careful(os.rename)), \
            mock.patch.object(Path, "unlink", _careful(Path.unlink)), \
            mock.patch.object(ledger.constants, "WINDOWS", True), \
            mock.patch.dict(sys.modules, {"msvcrt": msvcrt}):
        yield


# ---- raw lines ----------------------------------------------------------------------


def _marker(repo: Path) -> jsonl.weekly.Marker | None:
    """The marker of the ledger of `repo`; None when it is in one file."""
    path: Path = repo / LEDGER
    return jsonl.weekly.marker_of(path.read_bytes()) if path.exists() else None


def _add(path: Path, data: bytes) -> None:
    """Appends `data` to the file, which may not be there yet."""
    with path.open("ab") as f:
        f.write(data)


def _week(line: str, before: str) -> str:
    """The week's file of `line`; `before` for a line without a readable time."""
    try:
        return jsonl.weekly.week_name(str(json.loads(line)["ts"]))
    except (ValueError, KeyError, TypeError):
        return before


def append(repo: Path, *lines: str) -> None:
    """Adds `lines` at the end of the ledger, in the form that it has."""
    found: jsonl.weekly.Marker | None = _marker(repo)
    if found is None:
        _add(repo / LEDGER, "".join(x + "\n" for x in lines).encode("utf-8"))
        return
    name: str = jsonl.weekly.week_name("2027-01-01")  # for a first line without a time
    for line in lines:
        name = _week(line, name)
        path: Path = repo / ledger.constants.DIR_REL / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(jsonl.weekly.head(found.project, name))
        _add(path, (line + "\n").encode("utf-8"))


def write(repo: Path, lines: Iterable[str], project: str = "") -> None:
    """Makes the ledger of `repo`, which has none yet: in one file, or in weekly files
    for the project id `project`; without a line one with its first line, as a marker
    alone says that the files are lost."""
    (repo / LEDGER).parent.mkdir(parents=True, exist_ok=True)
    (repo / LEDGER).write_bytes(jsonl.weekly.marker(project) if project else b"")
    append(repo, *lines)
    if project and not jsonl.weekly.stats(repo):
        name: str = jsonl.weekly.week_name("2027-01-01")
        (repo / ledger.constants.DIR_REL / name).parent.mkdir(parents=True)
        (repo / ledger.constants.DIR_REL / name).write_bytes(
            jsonl.weekly.head(project, name)
        )


def put(repo: Path, lines: Iterable[str], project: str) -> None:
    """Puts `lines`, written as in one file, in place of the ledger of `repo`: in the
    form that it has, or in weekly files of `project` when it has none yet."""
    if not (repo / LEDGER).exists():
        write(repo, in_weeks(lines), project)
        return
    found: jsonl.weekly.Marker | None = _marker(repo)
    if found is None:
        (repo / LEDGER).write_bytes("".join(x + "\n" for x in lines).encode("utf-8"))
        return
    for name in jsonl.weekly.stats(repo):
        (repo / ledger.constants.DIR_REL / name).write_bytes(
            jsonl.weekly.head(found.project, name)
        )
    append(repo, *in_weeks(lines))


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
        for name in sorted(jsonl.weekly.stats(repo))
        for line in _lines(repo / ledger.constants.DIR_REL / name)
        if not jsonl.weekly.projects(line.encode("utf-8"))
    ]


def files(repo: Path) -> dict[str, bytes]:
    """Every file of the ledger with its bytes, the marker too: a line written there
    is a change as well."""
    found: list[Path] = [
        repo / LEDGER,
        *sorted((repo / ledger.constants.DIR_REL).rglob("*")),
    ]
    return {str(p.relative_to(repo)): p.read_bytes() for p in found if p.is_file()}


def init(repo: Path) -> None:
    """Gives `repo`, which has no entry yet, a ledger in weekly files, as rk init
    does."""
    (repo / LEDGER).parent.mkdir(parents=True, exist_ok=True)
    persistence.begin.begin(repo)


def place(repo: Path, n: int) -> str:
    """What a message calls the n-th line of `read`: "pm/ledger.jsonl:3", or the week's
    file and its line, "2026/12-W52-ledger.jsonl:4"."""
    if _marker(repo) is None:
        return f"{LEDGER}:{n}"
    at: int = 0
    for name in sorted(jsonl.weekly.stats(repo)):
        for no, line in enumerate(_lines(repo / ledger.constants.DIR_REL / name), 1):
            if jsonl.weekly.projects(line.encode("utf-8")):
                continue
            at += 1
            if at == n:
                return f"{name}:{no}"
    raise AssertionError(f"the ledger of {repo} has no line {n}")


def in_weeks(lines: Iterable[str], before: Iterable[str] = ()) -> list[str]:
    """Lines written by hand in the old form, as weekly files have them: each with the
    fixed id of its entry, without which it does not count. `before`: the lines that
    the ledger has already. What cannot be read stays as it is."""
    old: list[str] = list(before)
    new: list[str] = list(lines)
    uids: dict[str, str] = {}
    for text in [*old, *new]:  # first all adds: a set may stand above its add
        try:
            add: core.change.Event = json.loads(text)
            if add["ev"] == "add":
                eid: str = str(add["id"])
                uids[eid] = core.change.line_ids(add).get(eid) or core.change.line_key(
                    add
                )
        except (ValueError, KeyError, TypeError):
            pass
    out: list[str] = []
    for text in new:
        try:
            line: core.change.Event = json.loads(text)
            eid = str(line["id"])
            key: str = core.change.line_key(line)
            uid: str = key if line["ev"] == "add" else uids.get(eid, key)
            line["ids"] = line.get("ids") or {eid: uid}
            text = json.dumps(line)
        except (ValueError, KeyError, TypeError):
            pass
        out.append(text)
    return out


def fetched(repo: Path, *command: str) -> int:
    """Runs one rk command in this process, its output thrown away, and counts the
    entries it read out of the index, each once: a test compares two sizes of ledger, so
    it needs no clock."""
    count: int = 0
    real: Callable[[sqlite.book.Source, sqlite3.Row], core.entry.Entry] = (
        sqlite.book.Source.entry
    )

    def counted(source: sqlite.book.Source, row: sqlite3.Row) -> core.entry.Entry:
        """`Source.entry`; an entry that the book has already does not count."""
        nonlocal count
        count += row["id"] not in source.seen
        return real(source, row)

    argv: list[str] = ["rk", *command, "--repo", str(repo)]
    with mock.patch.object(sqlite.book.Source, "entry", counted):
        with mock.patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(io.StringIO()):
                assert rk.main() == 0, command
    return count


if __name__ == "__main__":  # `new_ledger` of the shell suites (test_stand_in.py)
    write(Path(sys.argv[1]), in_weeks(sys.argv[2:]), "0123456789abcdef")
