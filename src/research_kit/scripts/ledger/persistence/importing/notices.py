"""What happened to the ledger that the user has not been told yet."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Iterable
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, persistence, project
from research_kit.scripts.ledger.persistence import jsonl, sqlite

TOLD_DAYS: int = 14  # a number that changed longer ago is no news (quiet new clones)
LATER: str = "! "  # before a line in the told file that the user has yet to read

DAMAGE: str = "weekly "  # before a key in the told file that stands for damage
WAITS: str = "waits "  # before one for a file that stays while nothing changes
# between the word on a number that changed and the entries that name the old one
IN_TEXTS: str = "; the old number still stands in the texts of "


# ---- what the user does not know yet ------------------------------------------------
def untold(repo: Path) -> dict[str, str]:
    """What the user of this computer does not know yet of numbers that changed, line
    -> the key `told` keeps: the receipts of the repairs of this run (REPAIRS,
    taken out; key ""), then what `join_copies` did or left alone, and what
    `_untold_of_weeks` finds. A ledger or an index that cannot be read: only what is
    known without it."""
    out: dict[str, str] = dict.fromkeys(persistence.repair.REPAIRS.take(), "")
    path: Path | None = told_file(repo)
    kept: set[str] = set(told_keys(path)) if path else set()
    out.update((k[len(LATER):], k) for k in sorted(kept) if k.startswith(LATER))
    try:
        out = _as_now(repo, out) if out else out
        if path is not None:
            news: dict[str, str] = _untold_of_weeks(repo, kept, path.parent)
            for line in news:  # the receipt of this run says less (`_in_texts`)
                out.pop(line.partition(IN_TEXTS)[0], None)
            out.update(news)
    except (OSError, ledger.errors.LedgerError):
        pass
    except Exception as e:  # the command itself says what is wrong with the index
        # and one that has written must not fail for what can be told the next time
        if not sqlite.database.index_error(e) and not persistence.repair.WROTE.get():
            raise
        sqlite.database.doubt(e)
    return out


def _as_now(repo: Path, said: dict[str, str]) -> dict[str, str]:
    """What `untold` says, `said`, with the numbers of now: a repair gives an entry a
    number, and an earlier renumber line, joined after it by the same command, another
    one."""
    late: list[tuple[str, str, str]] = []
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        for r in con.execute(
            "SELECT old, new, id, json FROM moves JOIN entries "
            "ON entries.uid = moves.uid WHERE new != id"
        ):
            e: core.entry.Entry = core.entry.Entry(**json.loads(r["json"]))
            # the title may have changed since, too
            start, end = core.numbers.moved_line([r["old"]], "\0", r["new"]).split("\0")
            had: list[str] = core.entry.numbers_before(e)
            late.append((start, end, core.numbers.moved_line(had, e.title, e.id)))
    return {
        next((x for a, b, x in late if line.startswith(a) and line.endswith(b)), line):
        key for line, key in said.items()
    }


def told(repo: Path, keys: Iterable[str]) -> None:
    """Keeps that this computer's user was told `keys` (`untold`)."""
    new: set[str] = {k for x in keys for k in x.split("\n") if k}
    waited: set[str] = {k for k in new if k.startswith(LATER)}
    keep_told(repo, new - waited, waited)


def _untold_of_weeks(repo: Path, kept: set[str], folder: Path) -> dict[str, str]:
    """As in `untold`: what is wrong with the files, and the entries that got another
    number in the last TOLD_DAYS days. {} when `folder` could not keep that they were
    told. Damage that is over is forgotten: when it comes back, it is news.
    Of the lines that are gone each is told once, and none that another branch or a
    stash holds."""
    new: dict[str, str] = {}
    since: float = time.time() - TOLD_DAYS * 86400
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        for said in sqlite.check.unread(con):
            about: bytes = said.encode("utf-8", "replace")
            new[said] = f"{DAMAGE}{hashlib.sha256(about).hexdigest()[:16]}"
        gone: dict[int, tuple[str, str]] = {  # line -> its key, its file
            r["hash"]: (f"{DAMAGE}{r['hash']}", r["part"])
            for r in con.execute("SELECT hash, part FROM gone")
        }
        if not sqlite.database.is_memory(con):  # that one knows only of this computer's
            over: set[str] = {k for k in kept if k.startswith(DAMAGE)}
            over -= {*new.values(), *(key for key, _ in gone.values())}
            keep_told(repo, set(), over)
        known: set[int] = {h for h, (key, _) in gone.items() if key in kept}
        if len(known) < len(gone):
            # a branch switch takes lines away on purpose; kept: git is asked once
            there: set[int] = gone.keys() & {
                sqlite.check.line_hash(x)
                for x in project.git_call.git_added_lines(repo, sorted({
                    f"{ledger.constants.DIR_REL}/{part}" for _, part in gone.values()
                }))
            }
            keep_told(repo, {gone[h][0] for h in there}, set())
            for said, lines in sqlite.check.lost(con, but=known | there).items():
                new[said] = "\n".join(gone[h][0] for h in lines)
        for r in con.execute(
            "SELECT DISTINCT entries.uid, id, json FROM moves JOIN entries "
            "ON entries.uid = moves.uid WHERE at > ? ORDER BY first_line", (since,)
        ):
            e: core.entry.Entry = core.entry.Entry(**json.loads(r["json"]))
            had: list[str] = core.entry.numbers_before(e)
            key: str = f"{r['uid'][:ledger.constants.ON_HEX]} {e.id}"
            if key not in kept:
                texts: str = _in_texts(con, had)
                new[core.numbers.moved_line(had, e.title, e.id) + texts] = key
    new = {said: key for said, key in new.items() if key not in kept}
    return new if new and can_keep(folder) else {}


def _in_texts(con: sqlite3.Connection, had: list[str]) -> str:
    """The word on the entries whose title, desc or note has one of the numbers `had`,
    which another entry has now; "" without one. Only a reader knows which is meant."""
    where: str = " OR ".join(["instr(json, ?)"] * len(had)) or "0"
    found: list[str] = []
    for r in con.execute(
        f"SELECT id, json FROM entries WHERE {where} ORDER BY first_line", had
    ):
        e: core.entry.Entry = core.entry.Entry(**json.loads(r["json"]))
        text: str = f"{e.title} {e.desc} {e.note}"
        if not set(had).isdisjoint(ledger.constants.ANY_ID_RE.findall(text)):
            found.append(r["id"])
    more: str = f" and {len(found) - 5} more" if len(found) > 5 else ""
    names: str = f"{', '.join(found[:5])}{more}"
    return f"{IN_TEXTS}{names}: see which entry each means" if found else ""


def can_keep(folder: Path) -> bool:
    """Whether rk can write into `folder`, which it makes."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.access(folder, os.W_OK)


def told_file(repo: Path) -> Path | None:
    """The file that keeps what this computer told of the ledger of `repo`; None
    without a home."""
    return jsonl.written.cache_file(repo, "told", ".json")


def told_keys(path: Path) -> list[str]:
    """What the told file `path` holds; [] when it cannot be read."""
    try:
        keys: object = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return []
    return [str(x) for x in keys] if isinstance(keys, list) else []


def keep_told(repo: Path, more: set[str], less: set[str]) -> None:
    """Puts `more` into the told file and takes `less` out."""
    path: Path | None = told_file(repo)
    if path is not None and (more or less):
        keys: list[str] = sorted({*told_keys(path), *more} - less)
        jsonl.written.write_cache(path, json.dumps(keys).encode("ascii"))
