"""The user's visits to the status page, one file per computer and project: its name,
what it holds, what was not there at a visit.
"""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path

from research_kit.scripts.ledger import trace

VISIT_GAP: datetime.timedelta = datetime.timedelta(minutes=30)  # ends a visit
VISITS_KEPT: int = 100  # visits whose lines are known: for a page that stays open
# ponytail: at some 21 bytes a ledger line 400,000 lines fit; beyond that only the
# times are kept and decide. Drop the lines of the oldest visit if a ledger gets there.
VISIT_BYTES: int = 1 << 23


def read_small(f: Path, most: int) -> bytes | None:
    """Content of a regular file of at most `most` bytes, else None. A symlink is
    not followed and a FIFO or device is never read, so this cannot block."""
    flags: int = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    if not hasattr(os, "O_NOFOLLOW") and f.is_symlink():  # Windows
        return None
    try:
        fd: int = os.open(f, flags | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data: bytes = os.read(fd, most + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) <= most else None


def file_name(repo: Path) -> str:
    """The name of the file with the visits to the status page of `repo`."""
    key: str = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()
    return f"visit-{key[:16]}.json"


def line_hashes(con: sqlite3.Connection) -> list[int]:
    """The names the index `con` gives the ledger's lines: they tell which lines were
    here at a visit, also after a merge moved them."""
    return [h for (h,) in con.execute("SELECT hash FROM lines ORDER BY line")]


def new_lines(con: sqlite3.Connection, had: frozenset[int]) -> set[int]:
    """The numbers of the lines of the index `con` that are not among `had`."""
    return {
        n for n, h in con.execute("SELECT line, hash FROM lines") if h not in had
    }


def _time(x: object) -> str:
    """`x` if it names a moment, else ""."""
    return x if isinstance(x, str) and trace.data.when(x) else ""


class Visits:
    """The visit file of `repo` in `folder`, read once; a broken one counts as none.
    It holds `last`, the newest visit, `before`, the one before it, `hashes`, those of
    all ledger lines in the order in which they came, and `counts`, how many of them
    there were at each visit."""

    def __init__(self, folder: Path | None, repo: Path) -> None:
        """Reads and checks the file; without a folder there is none."""
        d: object = {}
        if folder is not None:
            with contextlib.suppress(ValueError, RecursionError):
                d = json.loads(
                    read_small(folder / file_name(repo), VISIT_BYTES) or b"{}")
        if not isinstance(d, dict):
            d = {}
        self.last: str = _time(d.get("last"))
        self.before: str = _time(d.get("before"))
        # an older viewer kept other hashes, under other keys: there the time decides
        hashes: object = d.get("hashes")
        counts: object = d.get("counts")
        known: bool = (
            isinstance(hashes, list) and isinstance(counts, dict)
            and all(type(h) is int for h in hashes)
        )
        self.hashes: list[int] = hashes if known else []
        self.counts: dict[str, int] = counts if known else {}

    def _over(self, now: datetime.datetime) -> bool:
        """Whether the newest visit has ended: a reload or a page left open belongs to
        it. One in the future: the clock was wrong then, its lines are right."""
        last: datetime.datetime | None = trace.data.when(self.last)
        return last is not None and (now - last > VISIT_GAP or (
            last - now > VISIT_GAP and self.last in self.counts))

    def since(self) -> str:
        """When the user last looked: the newest visit, or the one before it while that
        one goes on; "" when it is not known."""
        if self._over(datetime.datetime.now().astimezone()):
            return self.last
        return self.before

    def lines_then(self, visit: str) -> frozenset[int] | None:
        """The lines the ledger had at `visit`; None when the file does not say (an
        older file, a visit long ago, a time that was no visit)."""
        n: object = self.counts.get(visit)
        if type(n) is not int or not 0 <= n <= len(self.hashes):
            return None
        return frozenset(self.hashes[:n])

    def noted(self, now: datetime.datetime, current: list[int]) -> str:
        """The file's new text: the user looks `now`, the ledger has the lines
        `current`. `before` moves only once the visit of `last` is over."""
        before: str = self.before
        counts: dict[str, int] = dict(self.counts)
        if self._over(now):
            before = self.last
        else:
            counts.pop(self.last, None)  # the same visit goes on
        hashes: list[int] = list(dict.fromkeys([*self.hashes, *current]))
        stamp: str = now.isoformat(timespec="seconds")
        counts = dict([*counts.items(), (stamp, len(hashes))][-VISITS_KEPT:])
        times: dict[str, object] = {"before": before, "last": stamp}
        text: str = json.dumps({**times, "counts": counts, "hashes": hashes})
        if len(text) > VISIT_BYTES:
            return json.dumps(times)
        return text
