"""The lines that this computer wrote, kept to notice one that is lost."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import project
from research_kit.scripts.ledger.persistence import jsonl

WROTE_MAX: int = 500  # lines this computer wrote that it can say are gone


# ---- what this computer told its user, and what it wrote ----------------------------
def cache_file(repo: Path, folder: str, suffix: str, more: bytes = b"") -> Path | None:
    """The file in `folder` of rk's cache that is about the ledger of `repo`, a file of
    its own for each `more`; None without a home."""
    cache: Path | None = project.place.cache_folder()
    name: bytes = os.fsencode((repo / ledger.constants.LEDGER_REL).resolve()) + more
    key: str = hashlib.sha256(name).hexdigest()[:16]
    return cache / folder / f"{key}{suffix}" if cache else None


def write_cache(path: Path, data: bytes) -> None:
    """Replaces a file in rk's cache folder. One that cannot be written stays as it
    is: at worst something is told once more, or not at all."""
    with contextlib.suppress(OSError):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        project.place.write_replacing(path, data, private=True)


def first_line(raw: bytes) -> bytes:
    """The first line of a ledger: the same in every version of it."""
    end: int = raw.find(b"\n")
    return (raw if end < 0 else raw[:end]).strip()


def wrote_file(repo: Path, raw: bytes) -> Path | None:
    """The file with the lines this computer wrote into the ledger `raw`; None without
    a home. A new project at the place of an old one has another first line, and so a
    file of its own."""
    return cache_file(repo, "wrote", ".jsonl", b"\n" + first_line(raw))


def keep_written(repo: Path, raw: bytes, data: bytes) -> None:
    """Keeps the lines `data`, just written into the ledger with the marker `raw`, and
    those before them, WROTE_MAX in all, below the marker, which tells `rk migrate
    --from` whose they are. Under the ledger's lock."""
    said: jsonl.weekly.Marker | None = jsonl.weekly.marker_of(raw)
    assert said is not None  # else the write was refused
    mark: bytes = jsonl.weekly.marker(said.project)
    path: Path | None = wrote_file(repo, mark)
    if path is None:
        return
    try:
        old: bytes = path.read_bytes().removeprefix(mark)
    except OSError:
        old = b""
    lines: list[bytes] = (old + data.lstrip(b"\n")).splitlines(keepends=True)
    write_cache(path, mark + b"".join(lines[-WROTE_MAX:]))


def ids_in(lines: list[bytes]) -> str:
    """The entries that ledger lines are about, nine at most."""
    some: re.Pattern[bytes] = re.compile(rb'"id": "([A-Z]+-[0-9]+)"')
    ids: list[str] = list(dict.fromkeys(
        m[1].decode("ascii") for x in lines if (m := some.search(x))
    ))
    more: str = f" and {len(ids) - 9} more" if len(ids) > 9 else ""
    return ", ".join(ids[:9]) + more
