"""New lines go behind the file of their week, all of them or none."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger.persistence import jsonl


def write_lines(repo: Path, lines: list[bytes], project: str = "") -> None:
    """Puts each line behind the file of its week, by the date written in it; all of
    them, or none and the error. Only an rk that is killed between two weeks leaves the
    lines of the first one alone. The lines of a command are of one week, but for a
    clock that is behind and for midnight. `project`: whose ledger it is, when only the
    marker may be left of it. Whether the lines stay there, `missing` says."""
    project = project or jsonl.weekly.weekly(repo)
    with contextlib.ExitStack() as files:
        sizes: list[tuple[BinaryIO, int]] = []
        try:
            for name, own in sorted(_by_week(lines).items()):
                path: Path = repo / ledger.constants.DIR_REL / name
                path.parent.mkdir(parents=True, exist_ok=True)
                fh: BinaryIO = files.enter_context(path.open("ab+"))
                sizes.append((fh, os.fstat(fh.fileno()).st_size))
                _put(fh, name, project, own)
        except BaseException:
            for fh, size in sizes:
                os.ftruncate(fh.fileno(), size)
            raise


def _by_week(lines: list[bytes]) -> dict[str, list[bytes]]:
    """The week's file of each line -> its lines."""
    weeks: dict[str, list[bytes]] = {}
    for line in lines:
        weeks.setdefault(jsonl.weekly.week_name(json.loads(line)["ts"]), []).append(
            line
        )
    return weeks


def _put(fh: BinaryIO, name: str, project: str, lines: list[bytes]) -> None:
    """The lines `lines` behind the week's file `name`, open as `fh`: behind its first
    line, which a new or a damaged file gets, and never behind half a line."""
    data: bytes = b"\n".join(lines) + b"\n"
    first: bytes = jsonl.weekly.head(project, name)
    fh.seek(0)
    if fh.readline() != first:
        fh.seek(0)
        raw: bytes = fh.read()
        fault: jsonl.weekly.Fault | None = jsonl.weekly.fault(raw, project, name)
        if fault is not None and not fault.counts:
            raise ledger.errors.LedgerError(
                f"{ledger.constants.DIR_REL}/{name}: {fault.why}: nothing was written; "
                "move "
                f"the file out of {ledger.constants.DIR_REL}/, then run the command "
                "again"
            )
        if project not in jsonl.weekly.projects(raw):
            data = first + data
    size: int = fh.seek(0, os.SEEK_END)
    if size:
        fh.seek(size - 1)
        if fh.read(1) != b"\n":  # the power went while a line was written
            data = b"\n" + data
    jsonl.lock.write_whole(fh, data)
    jsonl.lock.to_disk(fh)


def missing(repo: Path, lines: list[bytes]) -> list[bytes]:
    """Those of `lines` that the files of their weeks do not hold: git or a sync service
    may have replaced one after a write."""
    out: list[bytes] = []
    for name, own in _by_week(lines).items():
        try:
            data: bytes = (repo / ledger.constants.DIR_REL / name).read_bytes()
        except FileNotFoundError:
            data = b""
        have: set[bytes] = {x.strip() for x in data.split(b"\n")}
        out += [x for x in own if x not in have]
    return out
