"""A ledger in one file becomes weekly files: compared first, then switched."""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, persistence, project
from research_kit.scripts.ledger.persistence import jsonl, sqlite
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

OLD_INDEX: str = "index.sqlite"  # that of rk 0.3.9 and older

LINKED: str = (
    f"{jsonl.weekly.FILE} is a link to another file, which would stay behind as it is. "
    "Put the file "
    f"itself there, or make the whole folder pm/ the link; then run rk migrate again; "
    f"{persistence.begin.AGAIN}"
)
OTHER_MOVE: str = (
    f"{persistence.begin.AGAIN}. Look at them with rk show. Most likely two changes of "
    "one entry have "
    "the same time, written in two time zones: give the one that counts a second more "
    f"in {jsonl.weekly.FILE}, by hand, then run rk migrate again"
)


def indexed_entries(repo: Path) -> dict[str, dict[str, object]]:
    """The entries of weekly files as their index has them."""
    with contextlib.closing(persistence.reading.open_index(repo)) as con:
        return {
            r["id"]: plain(core.entry.Entry(**json.loads(r["json"])))
            for r in con.execute("SELECT id, json FROM entries")
        }


def plain(e: core.entry.Entry) -> dict[str, object]:
    """An entry without the numbers of its lines, which go by the form."""
    return {k: v for k, v in vars(e).items() if k != "lines"}


def refuse_other(
    was: dict[str, dict[str, object]], now: dict[str, dict[str, object]], end: str
) -> None:
    """Refuses when the entries `now` are not what they `was`; `end` closes the
    message."""
    bad: list[str] = sorted(i for i in {*was, *now} if was.get(i) != now.get(i))
    if bad:
        raise ledger.errors.LedgerError(
            f"{len(bad)} of {len({*was, *now})} entries would not be as they are "
            f"({', '.join(bad[:5])}); {end}"
        )


# ---- the move, step by step ---------------------------------------------------------
@dataclass
class _Move:
    """An old ledger, and the weekly files that it becomes."""

    raw: bytes
    state: core.entry.State
    project: str
    files: dict[str, bytes]  # name below pm/ledger/ -> what goes into it


def _refuse_timeless(rows: list[core.change.Line]) -> None:
    """Refuses a ledger with a line that belongs to no week."""
    for n, ev in rows:
        if not jsonl.weekly.week_of(ev):
            raise ledger.errors.LedgerError(
                f"{jsonl.weekly.FILE}:{n}: no time that rk can read "
                f"({ev.get('ts')!r}); give the "
                "line the one of the line above it, then run rk migrate again; "
                f"{persistence.begin.AGAIN}"
            )


def _read(repo: Path, fh: BinaryIO) -> tuple[_Move, list[str]]:
    """(the move of the locked ledger `fh`, as it is now; a receipt for each entry that
    got a number of its own first, by a line in the old file). Refuses before it writes
    that line."""
    fh.seek(0)
    raw: bytes = fh.read()
    rows: list[core.change.Line] = jsonl.line.numbered_lines(raw)
    if not rows:
        raise ledger.errors.LedgerError(jsonl.weekly.REPLACED)
    _refuse_timeless(rows)
    _refuse_strangers(repo, rows)
    raw, said, state = v0_3_9_to_v0_3_10.old_ledger.mend(fh, raw, "rk")
    project_id: str = v0_3_9_to_v0_3_10.old_ledger.project_of([ev for _, ev in rows])
    by: dict[str, list[bytes]] = {}
    for line in v0_3_9_to_v0_3_10.old_ledger.all_with_ids(raw).values():
        by.setdefault(jsonl.weekly.week_of(json.loads(line)), []).append(line)
    files: dict[str, bytes] = {
        name: jsonl.weekly.head(project_id, name)
        + b"".join(x + b"\n" for x in by[name])
        for name in sorted(by)
    }
    return _Move(raw, state, project_id, files), said


def _back_up(repo: Path, raw: bytes) -> Path:
    """The old ledger, kept in pm/backups/: once, also when a move is begun again."""
    folder: Path = repo / jsonl.weekly.BACKUP_REL
    for old in sorted(folder.glob("before-weeks-*.jsonl")):
        if old.stat().st_size == len(raw) and old.read_bytes() == raw:
            return old
    out: Path = project.place.free(folder, "before-weeks-", ".jsonl")
    jsonl.lock.move_to_disk(out, raw)
    return out


def _write_beside(repo: Path, move: _Move) -> None:
    """Writes the weekly files into the side folder, over those of a move that was
    broken off, with a marker, so that they can be read there."""
    side: Path = repo / jsonl.weekly.SIDE_REL
    for name, data in move.files.items():
        jsonl.lock.move_to_disk(side / jsonl.weekly.FOLDER / name, data)
    jsonl.lock.move_to_disk(side / jsonl.weekly.FILE, jsonl.weekly.marker(move.project))


def _compare(repo: Path, move: _Move) -> None:
    """Reads the side folder from the disk and refuses it unless it is what was written,
    has every line, letter for letter, and every entry is what today's reader makes of
    the old file."""
    side: Path = repo / jsonl.weekly.SIDE_REL
    files: dict[str, bytes] = {
        x: (side / jsonl.weekly.FOLDER / x).read_bytes()
        for x in jsonl.weekly.week_files(side)
    }
    if files != move.files:
        raise ledger.errors.LedgerError(
            f"{jsonl.weekly.SIDE_REL}/ is not as it was written; "
            f"{persistence.begin.AGAIN}"
        )
    was: set[bytes] = set(jsonl.weekly.lines_in(move.raw))
    found: set[bytes] = {
        x if x in was else jsonl.line.without_ids(x)
        for data in files.values() for x in jsonl.weekly.lines_in(data)
    }
    if found != was:
        raise ledger.errors.LedgerError(
            f"{len(was ^ found)} lines are missing or not as they were; "
            f"{persistence.begin.AGAIN}"
        )
    old: dict[str, dict[str, object]] = {i: plain(e) for i, e in move.state.items()}
    try:
        refuse_other(old, indexed_entries(side), OTHER_MOVE)
    finally:
        v0_3_9_to_v0_3_10.side.drop_index(side)


def _refuse_strangers(repo: Path, rows: list[core.change.Line]) -> None:
    """Refuses a side folder with a week that this ledger does not have: what a move of
    another state of the ledger has left there. Before the first write; `_compare` sees
    one that comes later."""
    more: set[str] = jsonl.weekly.week_files(repo / jsonl.weekly.SIDE_REL).keys() - {
        jsonl.weekly.week_of(ev) for _, ev in rows
    }
    if more:
        raise ledger.errors.LedgerError(
            f"{jsonl.weekly.SIDE_REL}/ is of another ledger ({len(more)} files more "
            "than this one "
            "has weeks); move it away, then run rk migrate again; "
            f"{persistence.begin.AGAIN}"
        )


def _switch(repo: Path, fh: BinaryIO, move: _Move) -> Path | None:
    """The weekly files are the ledger from here on: the folder, then the marker. The
    old file, which has another name now: git, a sync service, or on Windows another rk
    may have written into it after it was compared."""
    path: Path = repo / jsonl.weekly.FILE
    if not jsonl.lock.is_file(fh, path) or path.read_bytes() != move.raw:
        raise ledger.errors.LedgerError(jsonl.weekly.REPLACED)
    persistence.begin.put_folder(repo)
    with jsonl.lock.let_go(fh):
        return persistence.begin.put_marker(repo, move.project)


def _join_late(
    repo: Path, move: _Move, beside: Path | None, kept: Path
) -> list[str]:
    """Takes over what came into the old file, now `beside`, after it was read; a
    receipt. When nothing came, it takes the place of its copy `kept`."""
    if beside is None or beside.read_bytes() != move.raw:
        return v0_3_9_to_v0_3_10.late.join_beside(repo, beside)
    with contextlib.suppress(OSError):  # else the next command puts it away
        project.place.replace_file(beside, kept)
    return []


def list_old_commits(repo: Path) -> list[str]:
    """Logs, once, which entries the commits from before the move name by a number
    alone, while the numbers still mean what they meant; a receipt. Only the computer
    that made the move has its backup, and finishes a move that was broken off."""
    if not any((repo / jsonl.weekly.BACKUP_REL).glob("before-weeks-*.jsonl")):
        return []
    said: list[str] = []

    def build(state: core.entry.State) -> list[core.change.Event]:
        """The line of the list, when there is something to list."""
        if any("old_commits" in e.extra for e in state.values()):
            return []
        found: git.commits.OldCommits = git.commits.old_commits(repo, state)
        said.extend(_commits_line(found))
        return [] if found.line is None else [found.line]

    persistence.writing.append(repo, build)
    return said


def _move(repo: Path) -> list[str]:
    """The whole move of a ledger in one file."""
    persistence.begin.refuse_leftovers(repo)
    fh: BinaryIO = jsonl.lock.open_ledger(repo)
    with fh:
        try:
            move, repaired = _read(repo, fh)
            kept: Path = _back_up(repo, move.raw)
            _write_beside(repo, move)
            _compare(repo, move)
            beside: Path | None = _switch(repo, fh, move)
        finally:
            if not fh.closed:
                jsonl.lock.unlock(fh)
    said: list[str] = _join_late(repo, move, beside, kept)
    persistence.reading.open_index(repo).close()
    how: str = "moved, and what came meanwhile" if said else "all as they were"
    return [
        f"{len(jsonl.weekly.lines_in(move.raw))} lines, {len(move.state)} entries, "
        f"{len(move.files)} weeks: {how}. They are in {jsonl.weekly.FOLDER}/",
        *said,
        *(f"repaired: {x}" for x in repaired),
        f"the old file: {v0_3_9_to_v0_3_10.side.rel(repo, kept)}",
        *_old_index_line(repo),
    ]


def _commits_line(listed: git.commits.OldCommits) -> list[str]:
    """The receipt of the list of old commits; none when there was nothing to say."""
    if listed.line is None and not listed.without:
        return []
    about: str = f" ({listed.line['id']})" if listed.line is not None else ""
    return [
        f"old commits: {listed.listed} listed with their entries{about}, "
        f"{listed.doubtful} of them doubtful; {listed.without} name no entry"
    ]


def _old_index_line(repo: Path) -> list[str]:
    """The word on the index of an older rk, which nothing reads any more."""
    path: Path = sqlite.database.index_dir(repo) / OLD_INDEX
    if not path.is_file():
        return []
    size: float = path.stat().st_size / 1e6
    return [
        f"left over: {path} ({size:.1f} MB), the index of an older rk; no rk reads it "
        "here any more, you can delete it"
    ]


def migrate(repo: Path) -> list[str]:
    """The step from form 1, one file, which may be empty, to weekly files; what it did,
    line by line."""
    path: Path = repo / jsonl.weekly.FILE
    return _move(repo) if path.read_bytes().strip() else [persistence.begin.begin(repo)]


def refuse_link(repo: Path) -> None:
    """Refuses a pm/ledger.jsonl that is a link."""
    if (repo / jsonl.weekly.FILE).is_symlink():
        raise ledger.errors.LedgerError(LINKED)
