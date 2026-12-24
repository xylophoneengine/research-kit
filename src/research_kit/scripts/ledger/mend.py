"""A second ledger file is joined, and what changed is told.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import time
from collections.abc import Iterable
from pathlib import Path

from research_kit.scripts import ledger

TOLD_DAYS: int = 14  # a number that changed longer ago is no news (quiet new clones)
LATER: str = "! "  # before a line in the told file that the user has yet to read


def untold(repo: Path) -> dict[str, str]:
    """What the user of this computer does not know yet of numbers that changed, line
    -> the key `told` keeps: the receipts of the repairs of this run (MENDED, taken
    out; key "") and each entry that got another number in the last TOLD_DAYS days, on
    whichever computer; then the lines of those days that may mean another entry than
    they count for (`_guess_lines`). Only the receipts when `told` could not keep it.
    Before these: what `join_copies` did or left alone, and lines that are gone
    (`_untold_gone`)."""
    out: dict[str, str] = dict.fromkeys(ledger.store.MENDED, "")
    ledger.store.MENDED.clear()
    path: Path | None = ledger.store._told_file(repo)
    kept: set[str] = set(ledger.store._told_keys(path)) if path else set()
    out.update((k[len(LATER):], k) for k in sorted(kept) if k.startswith(LATER))
    try:
        raw: bytes = (repo / ledger.constants.LEDGER_REL).read_bytes()
        out.update(_untold_gone(repo, raw, kept))
        if path is None or b'"renumber"' not in raw:
            return out
        lines: list[bytes] = raw.split(b"\n")
        moves: list[tuple[int, dict[str, object]]] = [
            x
            for x in ledger.model._rows(
                b"\n".join(x for x in lines if b'"renumber"' in x)
            )
            if x[1].get("ev") == "renumber"
        ]
        if not moves:
            return out
        since: float = time.time() - TOLD_DAYS * 86400
        new: dict[str, str] = {}  # key -> the number the entry has now
        for _, ev in ledger.numbers._renumbered(moves):
            now: str = str(ev["id"])
            key: str = f"{ledger.numbers._on(ev)[now]} {now}"
            if (ledger.model._time(ev) or 0.0) > since and key not in kept:
                new[key] = now
        left: set[bytes] = {
            ledger.numbers._move(n, ev)[0].encode("ascii") for n, ev in moves
        }
        # no \b before it: a pattern that starts with text is found six times faster
        some: re.Pattern[bytes] = re.compile(rb"(?:%s)(?![0-9])" % b"|".join(left))
        guessed: list[ledger.numbers.Guess] = []
        naming: bytes = b"\n".join(x if some.search(x) else b"" for x in lines)
        ledger.numbers._renumbered(ledger.model._rows(naming), guessed)
        last: float = max(ledger.model._time(ev) or 0.0 for _, ev in moves)
        guessed = [
            x for x in guessed if max(last, ledger.model._time(x[1]) or 0.0) > since
            and f"{ledger.model.line_key(x[1])} {x[2]}" not in kept
        ]
        if not new and not guessed:
            return out
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not os.access(path.parent, os.W_OK):
            return out
        state: dict[str, ledger.model.Entry] = ledger.model.fold(
            ledger.store._parse(raw)
        )
    except (OSError, ledger.model.LedgerError):
        return out
    for key, now in new.items():
        if now in state:
            e: ledger.model.Entry = state[now]
            out[
                ledger.numbers._moved_line(ledger.model.numbers_before(e), e.title, now)
            ] = key
    for text, keys in ledger.numbers._guess_lines(state, guessed).items():
        out[f"{ledger.constants.LEDGER_REL}, by an older kit: {text}"] = "\n".join(keys)
    return out


def told(repo: Path, keys: Iterable[str]) -> None:
    """Keeps that this computer's user was told `keys` (`untold`)."""
    new: set[str] = {k for x in keys for k in x.split("\n") if k}
    waited: set[str] = {k for k in new if k.startswith(LATER)}
    ledger.store._keep(repo, new - waited, waited)


# ---- a second ledger file in a cloud folder (T-541, D-646) -------------------
# Two computers write before a sync, and the service keeps both versions: one as the
# ledger, one beside it. Lines only the second one holds are appended; `on`, "a line
# counts once" and "the later change counts" do the rest. Nothing is deleted.

COPIES_REL: str = "pm/waste/ledger-copies"  # where a joined file goes
SETTLE_S: float = 3.0  # a file that changed later than this may still be written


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


def _repaired(raw: bytes) -> tuple[bytes, dict[str, ledger.model.Entry]]:
    """The ledger `raw` with the renumber lines it needs behind it, and its entries."""
    raw += ledger.store._line_bytes(
        raw, ledger.numbers._repair_lines(ledger.model._rows(raw), "rk")[0]
    )
    return raw, ledger.model.fold(ledger.store._parse(raw))


def _own_lines(raw: bytes, copy: bytes) -> tuple[list[bytes], str]:
    """(the lines of the second file `copy` that the ledger `raw` does not hold, why
    they cannot be joined: "" when they can)."""
    have: set[bytes] = {x.strip() for x in raw.split(b"\n")}
    own: list[bytes] = [
        x for x in dict.fromkeys(y.strip() for y in copy.split(b"\n"))
        if x and x not in have
    ]
    if not own:
        return own, ""
    if not raw.strip():  # the service may be writing it
        return own, "the ledger itself is empty"
    if ledger.store._first(copy) != ledger.store._first(raw):
        return own, "it does not start like the ledger, so it may be another project's"
    try:
        _repaired(copy)
    except ledger.model.LedgerError as err:
        why: str = (
            str(err)
            .removeprefix(ledger.constants.LEDGER_REL)
            .removesuffix(f"; {ledger.model._hint()}")
        )
        why = re.sub(r"^:(\d+): ", r"line \1: ", why).lstrip(": ")
        last: int = copy.count(b"\n") + 1
        if why == f"line {last}: not a JSON line":  # no line end behind it either
            why = "its last line is not finished"
        return own, why
    try:
        _repaired(ledger.store._both(raw, own))
    except ledger.model.LedgerError:
        try:
            _repaired(raw)
        except ledger.model.LedgerError:  # the ledger itself: every command says so
            return own, ""
        return own, (  # not the error: it may name a number that neither file has
            "the two do not fit together, probably because a line was edited by hand: "
            "find the line with the same id and time but other words in the two files, "
            "and copy the ledger's words into this file"
        )
    return own, ""


def _quoted(path: Path) -> str:
    """The file's name for a message, on one line whatever is in it."""
    return json.dumps(path.name, ensure_ascii=False)


def _put_aside(repo: Path, copy: Path) -> str:
    """Moves a joined file to COPIES_REL, never over another one; where it is now."""
    folder: Path = repo / COPIES_REL
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for n in itertools.count(1):
            to: Path = folder / (copy.name if n == 1 else f"{copy.name}.{n}")
            try:
                to.open("xb").close()  # the name is taken, by us
            except FileExistsError:
                continue
            try:
                ledger.model.replace_file(copy, to)
            except OSError:
                to.unlink()  # our empty file, not a joined one
                raise
            break
    except OSError as err:
        return f"which could not be moved and stays in pm/ ({err.strerror})"
    return f"now in {COPIES_REL}/"


def _join(repo: Path, copy: Path) -> tuple[str, str]:
    """Joins one second file: (its receipt, ""), or ("", why it is left alone). ("", "")
    when it has no line of its own, when the ledger itself cannot be read, and when the
    service changed one of the two files meanwhile: the next command tries again. The
    move comes last, when the lines are on disk in the file that is pm/ledger.jsonl
    now."""
    path: Path = repo / ledger.constants.LEDGER_REL
    with ledger.store._open_ledger(repo) as fh:
        try:
            fh.seek(0)
            raw: bytes = fh.read()
            was: os.stat_result = copy.stat()
            own, why = _own_lines(raw, copy.read_bytes())
            if why or not own:
                return "", why
            try:
                new, state = _repaired(ledger.store._both(raw, own))
            except ledger.model.LedgerError:
                return "", ""
            ledger.store._write_whole(fh, new[len(raw):])
            os.fsync(fh.fileno())
            now: os.stat_result = copy.stat()
            if not ledger.store._is_file(fh, path) or (
                (was.st_size, was.st_mtime_ns) != (now.st_size, now.st_mtime_ns)
            ):
                return "", ""
            where: str = _put_aside(repo, copy)
            ledger.status.write_status(repo, state, after_write=True)
        finally:
            ledger.store._unlock(fh)
    adds: int = sum(json.loads(x).get("ev") == "add" for x in own)
    sets: int = len(own) - adds
    what: list[str] = [f"{adds} {'entry' if adds == 1 else 'entries'}"] * bool(adds)
    what += [f"{sets} change{'s' * (sets != 1)}"] * bool(sets)
    return (
        f"a second ledger file was joined: {' and '.join(what)} "
        f"({ledger.store._ids_in(own)}) from {_quoted(copy)}, {where}"
    ), ""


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
        except (
            ledger.model.LedgerError
        ):  # the ledger is busy: the next command tries again
            break
        if receipt:
            said.append(receipt)
            more.add(LATER + receipt)
        elif why:  # tried again by every command, told once
            path: Path | None = ledger.store._told_file(repo)
            left: str = f"left {copy.name} {st.st_size} {st.st_mtime_ns}: {why}"
            if path is not None and left not in ledger.store._told_keys(path):
                text: str = f"{_quoted(copy)} in pm/ was not joined to the ledger: "
                more |= {left, LATER + text + why}
    ledger.store._keep(repo, more, set())
    return said


def _left_files(repo: Path, raw: bytes) -> list[str]:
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


def _gone_lines(repo: Path, raw: bytes) -> list[bytes]:
    """The lines this computer wrote (`_wrote`) that neither the ledger `raw` nor a
    second file holds: the service kept another version. None where git tracks the
    ledger: a branch switch takes lines away on purpose."""
    path: Path | None = ledger.store._wrote_file(repo, raw)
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
    return (
        []
        if gone and ledger.git.git_tracked(repo, ledger.constants.LEDGER_REL)
        else gone
    )


def _untold_gone(repo: Path, raw: bytes, kept: set[str]) -> dict[str, str]:
    """What the user does not know yet of `_gone_lines`, as in `untold`. Looks only
    when the ledger changed since the last look found nothing new: then the kept file
    has the ledger's time."""
    path: Path | None = ledger.store._wrote_file(repo, raw)
    try:
        st: os.stat_result = (repo / ledger.constants.LEDGER_REL).stat()
        if path is None or st.st_size != len(raw) or (
            path.stat().st_mtime_ns == st.st_mtime_ns
        ):
            return {}
        new: dict[str, bytes] = {
            f"gone {hashlib.sha256(x).hexdigest()[:16]}": x
            for x in _gone_lines(repo, raw)
        }
        new = {k: x for k, x in new.items() if k not in kept}
        if not new:
            os.utime(path, ns=(st.st_mtime_ns, st.st_mtime_ns))
            return {}
    except OSError:  # this computer wrote nothing yet
        return {}
    s, are, them, their = ("", "is", "it", "its") if len(new) == 1 else (
        "s", "are", "them", "their"
    )
    return {
        f"{len(new)} ledger line{s} that this computer wrote {are} gone from "
        f"{ledger.constants.LEDGER_REL} ({ledger.store._ids_in([*new.values()])}): the "
        "cloud service may have kept "
        f"another version of the file. rk does not put {them} back; {their} text: "
        f"{path}": "\n".join(new)
    }
