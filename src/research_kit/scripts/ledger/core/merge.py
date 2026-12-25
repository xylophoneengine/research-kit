"""A second ledger file is joined, and what changed is told.

A part of the ledger store: __init__.py lists all of them.

A second file (T-541, D-646): two computers write before a sync, and a cloud folder
keeps both versions, one as the ledger, one beside it. Lines only the second one holds
are appended; `on`, "a line counts once" and "the later change counts" do the rest.
Nothing is deleted.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
from collections.abc import Iterable
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core, git, search

TOLD_DAYS: int = 14  # a number that changed longer ago is no news (quiet new clones)
LATER: str = "! "  # before a line in the told file that the user has yet to read
COPIES_REL: str = "pm/waste/ledger-copies"  # where a joined file goes
DAMAGE: str = "weekly "  # before a key in the told file that stands for damage
SETTLE_S: float = 3.0  # a file that changed later than this may still be written


# ---- what the user does not know yet ------------------------------------------------


def untold(repo: Path) -> dict[str, str]:
    """What the user of this computer does not know yet of numbers that changed, line
    -> the key `told` keeps: the receipts of the repairs of this run (REPAIRS,
    taken out; key ""), then what `join_copies` did or left alone, lines that are gone
    (`_untold_gone`), and the numbers of the last days (`_untold_moves`). A ledger or
    an index that cannot be read: only what is known without it."""
    out: dict[str, str] = dict.fromkeys(core.store.REPAIRS.take(), "")
    path: Path | None = core.store.told_file(repo)
    kept: set[str] = set(core.store.told_keys(path)) if path else set()
    out.update((k[len(LATER):], k) for k in sorted(kept) if k.startswith(LATER))
    try:
        if core.store.weekly(repo) is not None:
            if path is not None:
                out.update(_untold_of_weeks(repo, kept, path.parent))
            return out
        raw: bytes
        mtime: int
        raw, mtime = core.store.read_file(repo)
        out.update(_untold_gone(repo, raw, mtime, kept))
        if path is not None:
            out.update(_untold_moves(raw, kept, path.parent))
    except (OSError, core.model.LedgerError):
        pass
    except Exception as e:  # the command itself says what is wrong with the index
        if not core.store.index_error(e):
            raise
    return out


def told(repo: Path, keys: Iterable[str]) -> None:
    """Keeps that this computer's user was told `keys` (`untold`)."""
    new: set[str] = {k for x in keys for k in x.split("\n") if k}
    waited: set[str] = {k for k in new if k.startswith(LATER)}
    core.store.keep_told(repo, new - waited, waited)


def _untold_of_weeks(repo: Path, kept: set[str], folder: Path) -> dict[str, str]:
    """As in `untold`, of weekly files: what is wrong with them, and the entries that
    got another number in the last TOLD_DAYS days. {} when `folder` could not keep that
    they were told. Damage that is over is forgotten: when it comes back, it is news."""
    new: dict[str, str] = {}
    since: float = time.time() - TOLD_DAYS * 86400
    with contextlib.closing(search.index.exact(repo)) as con:
        for said in search.partsindex.trouble(con):
            digest: str = hashlib.sha256(said.encode("utf-8", "replace")).hexdigest()
            new[said] = f"{DAMAGE}{digest[:16]}"
        if not search.index.is_memory(con):  # that one knows of no line that is gone
            over: set[str] = {k for k in kept if k.startswith(DAMAGE)}
            core.store.keep_told(repo, set(), over - set(new.values()))
        for r in con.execute(
            "SELECT DISTINCT entries.uid, id, json FROM moves JOIN entries "
            "ON entries.uid = moves.uid WHERE at > ? ORDER BY first_line", (since,)
        ):
            e: core.model.Entry = core.model.Entry(**json.loads(r["json"]))
            had: list[str] = core.model.numbers_before(e)
            key: str = f"{r['uid'][:ledger.constants.ON_HEX]} {e.id}"
            new[core.clashes.moved_line(had, e.title, e.id)] = key
    new = {said: key for said, key in new.items() if key not in kept}
    return new if new and _can_keep(folder) else {}


def _can_keep(folder: Path) -> bool:
    """Whether rk can write into `folder`, which it makes."""
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return os.access(folder, os.W_OK)


def _untold_moves(raw: bytes, kept: set[str], folder: Path) -> dict[str, str]:
    """As in `untold`: each entry of the ledger `raw` that got another number in the
    last TOLD_DAYS days, on whichever computer; then the lines of those days that may
    mean another entry than they count for (`guess_lines`). {} when `folder` could not
    keep that they were told."""
    if b'"renumber"' not in raw:
        return {}
    lines: list[bytes] = raw.split(b"\n")
    text: bytes = b"\n".join(x for x in lines if b'"renumber"' in x)
    moves: list[core.model.Line] = [
        x for x in core.model.numbered_lines(text) if x[1].get("ev") == "renumber"
    ]
    if not moves:
        return {}
    since: float = time.time() - TOLD_DAYS * 86400
    new: dict[str, str] = _new_numbers(moves, kept, since)
    guessed: list[core.clashes.Guess] = _new_guesses(lines, moves, kept, since)
    if not new and not guessed:
        return {}
    if not _can_keep(folder):
        return {}
    state: core.model.State = core.model.fold(core.store.parse(raw))
    out: dict[str, str] = {}
    for key, now in new.items():
        if now in state:
            e: core.model.Entry = state[now]
            had: list[str] = core.model.numbers_before(e)
            out[core.clashes.moved_line(had, e.title, now)] = key
    for said, keys in core.clashes.guess_lines(state, guessed).items():
        out[f"{ledger.constants.LEDGER_REL}, by an older kit: {said}"] = "\n".join(keys)
    return out


def _new_numbers(
    moves: list[core.model.Line], kept: set[str], since: float
) -> dict[str, str]:
    """The renumber lines `moves` after the time `since` that were not told (`kept`):
    key -> the number the entry has now."""
    new: dict[str, str] = {}
    for _, ev in core.clashes.renumbered(moves):
        now: str = str(ev["id"])
        key: str = f"{core.clashes.on_field(ev)[now]} {now}"
        if (core.model.time_of(ev) or 0.0) > since and key not in kept:
            new[key] = now
    return new


def _new_guesses(
    lines: list[bytes], moves: list[core.model.Line], kept: set[str], since: float
) -> list[core.clashes.Guess]:
    """The ledger `lines` that may mean another entry than they count for and were not
    told (`kept`), when they or the last of `moves` are from after `since`."""
    left: set[bytes] = {
        core.clashes.move_of(n, ev)[0].encode("ascii") for n, ev in moves
    }
    # no \b before it: a pattern that starts with text is found six times faster
    some: re.Pattern[bytes] = re.compile(rb"(?:%s)(?![0-9])" % b"|".join(left))
    naming: bytes = b"\n".join(x if some.search(x) else b"" for x in lines)
    guessed: list[core.clashes.Guess] = []
    core.clashes.renumbered(core.model.numbered_lines(naming), guessed)
    last: float = max(core.model.time_of(ev) or 0.0 for _, ev in moves)
    return [
        x for x in guessed if max(last, core.model.time_of(x[1]) or 0.0) > since
        and f"{core.model.line_key(x[1])} {x[2]}" not in kept
    ]


# ---- joining a second file ----------------------------------------------------------


def _second_files(repo: Path) -> list[Path]:
    """The files in pm/ whose names say they may be a second version of the ledger:
    Dropbox, iCloud, OneDrive, Google Drive, Syncthing and others all keep the start
    and the end of the name. What is in them decides (`_own_lines`)."""
    file: Path = repo / ledger.constants.LEDGER_REL
    try:
        with os.scandir(file.parent) as found:
            return sorted(
                file.parent / x.name for x in found
                if x.name.startswith(file.stem) and x.name.endswith(file.suffix)
                and x.name != file.name and x.is_file(follow_symlinks=False)
            )
    except OSError:
        return []


def _own_lines(raw: bytes, copy: bytes) -> tuple[list[bytes], str]:
    """(the lines of the second file `copy` that the ledger `raw` does not hold, why
    they cannot be joined: "" when they can)."""
    have: set[bytes] = {x.strip() for x in raw.split(b"\n")}
    own: list[bytes] = [
        x for x in dict.fromkeys(y.strip() for y in copy.split(b"\n"))
        if x and x not in have
    ]
    return own, _misfit(raw, copy, own) if own else ""


def _misfit(raw: bytes, copy: bytes, own: list[bytes]) -> str:
    """Why the lines `own` of `copy` cannot be joined to the ledger `raw`; "" when they
    can, and when the ledger itself is broken: every command says so."""
    if not raw.strip():  # the service may be writing it
        return "the ledger itself is empty"
    if core.store.first_line(copy) != core.store.first_line(raw):
        return "it does not start like the ledger, so it may be another project's"
    try:
        core.store.repaired(copy)
    except core.model.LedgerError as err:
        return _fault(copy, str(err))
    if _is_sound(core.store.joined(raw, own)) or not _is_sound(raw):
        return ""
    return (  # not the error: it may name a number that neither file has
        "the two do not fit together, probably because a line was edited by hand: "
        "find the line with the same id and time but other words in the two files, "
        "and copy the ledger's words into this file"
    )


def _is_sound(raw: bytes) -> bool:
    """Whether rk can read the ledger `raw`, double numbers aside."""
    try:
        core.store.repaired(raw)
    except core.model.LedgerError:
        return False
    return True


def _fault(copy: bytes, err: str) -> str:
    """The error `err` of the second file `copy` in words that do not take it for the
    ledger."""
    why: str = err.removeprefix(ledger.constants.LEDGER_REL).removesuffix(
        f"; {core.model.fix_hint()}"
    )
    why = re.sub(r"^:(\d+): ", r"line \1: ", why).lstrip(": ")
    last: int = copy.count(b"\n") + 1
    if why == f"line {last}: not a JSON line":  # no line end behind it either
        return "its last line is not finished"
    return why


def _quoted(path: Path) -> str:
    """The file's name for a message, on one line whatever is in it."""
    return json.dumps(path.name, ensure_ascii=False)


def _put_aside(repo: Path, copy: Path) -> str:
    """Moves a joined file to COPIES_REL, never over another one; where it is now."""
    folder: Path = repo / COPIES_REL
    try:
        folder.mkdir(parents=True, exist_ok=True)
        to: Path = _free_file(folder, copy.name)
        try:
            core.model.replace_file(copy, to)
        except OSError:
            to.unlink()  # our empty file, not a joined one
            raise
    except OSError as err:
        return f"which could not be moved and stays in pm/ ({err.strerror})"
    return f"now in {COPIES_REL}/"


def _free_file(folder: Path, name: str) -> Path:
    """A new, empty file in `folder`, so that its name is ours: `name`, else with a
    number from 2 behind it."""
    to: Path = folder / name
    n: int = 1
    while True:
        try:
            to.open("xb").close()
            return to
        except FileExistsError:
            n += 1
            to = folder / f"{name}.{n}"


def _join(repo: Path, copy: Path) -> tuple[str, str]:
    """Joins one second file: (its receipt, ""), or ("", why it is left alone). ("", "")
    when it has no line of its own, when the ledger itself cannot be read, and when the
    service changed one of the two files meanwhile: the next command tries again. The
    move comes last, when the lines are on disk in the file that is pm/ledger.jsonl
    now."""
    path: Path = repo / ledger.constants.LEDGER_REL
    with core.store.open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            was: os.stat_result = copy.stat()
            own, why = _own_lines(raw, copy.read_bytes())
            if why or not own:
                return "", why
            try:
                new, _, state = core.store.repaired(core.store.joined(raw, own))
            except core.model.LedgerError:
                return "", ""
            core.store.write_whole(fh, new[len(raw):])
            os.fsync(fh.fileno())
            now: os.stat_result = copy.stat()
            if not core.store.is_file(fh, path) or (
                (was.st_size, was.st_mtime_ns) != (now.st_size, now.st_mtime_ns)
            ):
                return "", ""
            where: str = _put_aside(repo, copy)
            core.status.write_status(repo, state, after_write=True)
        finally:
            core.store.unlock(fh)
    return (
        f"a second ledger file was joined: {_counted(own)} "
        f"({core.store.ids_in(own)}) from {_quoted(copy)}, {where}"
    ), ""


def _counted(own: list[bytes]) -> str:
    """How many entries and changes the joined lines `own` are."""
    adds: int = sum(json.loads(x).get("ev") == "add" for x in own)
    sets: int = len(own) - adds
    what: list[str] = [f"{adds} {'entry' if adds == 1 else 'entries'}"] * bool(adds)
    what += [f"{sets} change{'s' * (sets != 1)}"] * bool(sets)
    return " and ".join(what)


def join_copies(repo: Path) -> list[str]:
    """Joins every second ledger file in pm/ that has lines of its own; a receipt for
    each. rk's main calls it before a command, never under the ledger's lock. What the
    user should read, a file that is left alone too, waits in the told file (LATER)
    until a command or a hook has shown it."""
    said: list[str] = []
    more: set[str] = set()
    for copy in _second_files(repo):
        try:
            st: os.stat_result = copy.stat()
            age_s: list[float] = [time.time() - t for t in (st.st_mtime, st.st_ctime)]
            if any(0 <= x < SETTLE_S for x in age_s):
                continue
            receipt, why = _join(repo, copy)
        except OSError:  # it is gone, or the ledger cannot be written
            continue
        except core.model.LedgerError:  # it is busy: the next command tries again
            break
        if receipt:
            said.append(receipt)
            more.add(LATER + receipt)
        elif why:  # tried again by every command, told once
            path: Path | None = core.store.told_file(repo)
            left: str = f"left {copy.name} {st.st_size} {st.st_mtime_ns}: {why}"
            if path is not None and left not in core.store.told_keys(path):
                text: str = f"{_quoted(copy)} in pm/ was not joined to the ledger: "
                more |= {left, LATER + text + why}
    core.store.keep_told(repo, more, set())
    return said


def left_files(repo: Path, raw: bytes) -> list[str]:
    """For rk doctor: each second file that is still there, and why."""
    out: list[str] = []
    for copy in _second_files(repo):
        try:
            own, why = _own_lines(raw, copy.read_bytes())
        except OSError as err:
            own, why = [], f"it cannot be read ({err.strerror})"
        if own and not why:
            why = (
                f"{len(own)} line{'s' * (len(own) != 1)} of its own, joined by the "
                "next rk command"
            )
        out.append(f"{_quoted(copy)}: {why or 'no line of its own: a backup'}")
    return out


# ---- lines that are gone ------------------------------------------------------------


def gone_lines(repo: Path, raw: bytes) -> list[bytes]:
    """The lines this computer wrote (`_wrote`) that neither the ledger `raw` nor a
    second file holds: the service kept another version. None where git tracks the
    ledger: a branch switch takes lines away on purpose."""
    path: Path | None = core.store.wrote_file(repo, raw)
    try:
        gone: list[bytes] = path.read_bytes().splitlines() if path else []
    except OSError:
        return []
    for file in (None, *_second_files(repo)):
        if not gone:
            return []
        try:
            text: bytes = raw if file is None else file.read_bytes()
        except OSError:
            continue
        have: set[bytes] = {x.strip() for x in text.split(b"\n")}
        gone = [x for x in gone if x not in have]
    if gone and git.reading.git_tracked(repo, ledger.constants.LEDGER_REL):
        return []
    return gone


def _untold_gone(
    repo: Path, raw: bytes, mtime: int, kept: set[str]
) -> dict[str, str]:
    """What the user does not know yet of `gone_lines`, as in `untold`. Looks only
    when the ledger changed since the last look found nothing new: then the kept file
    has the ledger's time."""
    path: Path | None = core.store.wrote_file(repo, raw)
    try:
        if path is None or path.stat().st_mtime_ns == mtime:
            return {}
        new: dict[str, bytes] = {
            key: x
            for x in gone_lines(repo, raw)
            if (key := f"gone {hashlib.sha256(x).hexdigest()[:16]}") not in kept
        }
        if not new:
            os.utime(path, ns=(mtime, mtime))
            return {}
        # still being written: the next look tells it, as each line is told only once
        if core.store.read_file(repo) != (raw, mtime):
            return {}
    except OSError:  # this computer wrote nothing yet
        return {}
    s, are, them, their = ("", "is", "it", "its") if len(new) == 1 else (
        "s", "are", "them", "their"
    )
    return {
        f"{len(new)} ledger line{s} that this computer wrote {are} gone from "
        f"{ledger.constants.LEDGER_REL} ({core.store.ids_in([*new.values()])}): the "
        "cloud service may have kept "
        f"another version of the file. rk does not put {them} back; {their} text: "
        f"{path}": "\n".join(new)
    }
