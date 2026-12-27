"""The ledger's files, one for each week: names, first lines, marker, faults."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core
from research_kit.scripts.ledger.persistence import jsonl
from research_kit.scripts.migrations import v0_3_9_to_v0_3_10

COPIES_REL: str = "pm/waste/ledger-copies"  # where a joined file goes


def lines_in(raw: bytes) -> list[bytes]:
    """The lines of a ledger file of either form, each once, without those that only
    say whose ledger it is."""
    lines: Iterable[bytes] = (
        x.strip() for x in raw.removeprefix(BOM).split(b"\n")
    )
    return [
        x for x in dict.fromkeys(lines)
        if x and FORM_MARK not in x and not projects(x)
    ]


def week_of(ev: core.change.Event) -> str:
    """The week's file of a line; "" for one without a time that rk can read."""
    if core.change.time_of(ev) is None:
        return ""
    try:
        return week_name(str(ev["ts"]))
    except ValueError:  # Python reads more ways to write a date than rk writes
        return ""

SIDE_REL: str = "pm/.ledger-new"  # a small project of its own while the move runs
BACKUP_REL: str = "pm/backups"
BACKUP_RE: re.Pattern[str] = re.compile(
    r"before-weeks-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)"
)

FILE: str = ledger.constants.LEDGER_REL
FOLDER: str = ledger.constants.DIR_REL
FINDER_FILE: str = ".DS_Store"  # macOS puts one into any folder that was looked at

TWO_PROJECTS: str = (
    f"{FILE} and {FOLDER}/ are of two projects; move the one that does not belong here "
    "away. Nothing was written"
)

ONLY_FOLDER: str = (
    f"{FILE} is missing or empty, but the ledger is there, in {FOLDER}/. Nothing is "
    "lost and nothing was written. Run: rk migrate (it puts the one line of that file "
    "back)"
)
OLD_FILE: str = (
    f"{FILE} is the old ledger in one file again, beside the weekly files in {FOLDER}/"
    ": git or a sync service put it back, or a move was broken off. Nothing is lost "
    "and nothing was written. An old commit checked out? Then go back to your branch. "
    "Else run: rk migrate (it takes over the lines that the weekly files lack, then "
    "only those count)"
)
DAMAGED: str = (
    f"{FILE} has no line that rk can read; the ledger is in {FOLDER}/ and nothing is "
    "lost. Empty that one file by hand, then run: rk migrate (it writes its line anew)"
)


# ---- a marker and weekly files that do not go together ------------------------------
def check(repo: Path, raw: bytes) -> None:
    """Refuses a ledger of an older form, and one of which one half is missing or
    another one's, with the way out. Every reader and every writer comes through here.
    `raw`: what pm/ledger.jsonl holds, b"" when it is not there."""
    mark: Marker | None = marker_of(raw)
    names: list[str] = sorted(week_files(repo))
    if mark is None and not names:
        if (repo / FILE).is_file():
            raise Unmoved(1)
        return  # no ledger at all, which the caller says
    if mark is None:
        form_of(repo)  # a newer one first: no way out of this rk helps there
        if not raw.strip():
            raise ledger.errors.LedgerError(ONLY_FOLDER)
        refuse_foreign(repo, raw)
        raise ledger.errors.LedgerError(OLD_FILE)
    if mark.form < FORM:  # not in `marker_of`, which reads old commits too
        raise Unmoved(mark.form)
    if not names:
        raise ledger.errors.LedgerError(_only_marker(repo))
    try:
        own: bool = _has_own(repo, names, mark.project)
    except OSError as err:
        raise Unreadable(err) from None
    if not own:
        raise ledger.errors.LedgerError(TWO_PROJECTS)


class Unmoved(ledger.errors.LedgerError):
    """The refusal of a ledger that has an older `form`: rk migrate moves it."""

    def __init__(self, form: int) -> None:
        """Says whose form it is."""
        by: str = ledger.constants.WRITTEN_BY.get(form, "an older rk")
        super().__init__(
            f"this ledger was written by {by}. The user decides when it moves to the "
            "new form, as there is no way back: ask first, then follow rk guide "
            "migrate-weeks (rk migrate makes the move)"
        )


def refuse_unmoved(repo: Path) -> None:
    """`Unmoved` for a ledger of an older form, ahead of whoever writes beside it; what
    else is wrong with a ledger is said by who reads it."""
    try:
        weekly(repo)
    except Unmoved:
        raise
    except ledger.errors.LedgerError:
        pass


def _has_own(repo: Path, names: list[str], project: str) -> bool:
    """One of the weekly files `names` counts for `project`. Most often the first line
    of the first one says so, and no more is read."""
    folder: Path = repo / FOLDER
    for name in names:
        with contextlib.suppress(FileNotFoundError), (folder / name).open("rb") as fh:
            if names_project(fh.readline(), project):
                return True
    for name in names:
        with contextlib.suppress(FileNotFoundError):
            found_fault: Fault | None = fault(
                (folder / name).read_bytes(), project, name
            )
            if found_fault is None or found_fault.counts:
                return True
    return False


def _only_marker(repo: Path) -> str:
    """The word on a marker without weekly files, with what the newest backup lacks."""
    text: str = (
        f"{FILE} says that the ledger is in {FOLDER}/, but there is no file. Nothing "
        "was written. A sync service may still be at work: wait. With git: commit "
        f"{FOLDER}/ on the computer that has it, then pull here. "
    )
    found: list[Path] = sorted((repo / BACKUP_REL).glob("before-weeks-*.jsonl"))
    if not found:
        return f"{text}There is no backup of the old ledger in {BACKUP_REL}/ here"
    return (
        f"{text}Only if no computer has the folder any more: rk migrate --from "
        f"{BACKUP_REL}/{found[-1].name} brings the ledger of {day_of(found[-1])} back."
        " Entries made since then are not in it, and their numbers would be given again"
    )


def day_of(file: Path) -> str:
    """When the ledger was as `file` has it: by the name of a backup, else by the time
    of the file's last change."""
    m: re.Match[str] | None = BACKUP_RE.match(file.name)
    if m is not None:
        return f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}"
    return f"{datetime.fromtimestamp(file.stat().st_mtime):%Y-%m-%d %H:%M}"


def left_beside(repo: Path) -> list[str]:
    """The files in the side folder, by their names there; [] also without a folder. A
    .DS_Store counts for nothing."""
    side: Path = repo / SIDE_REL
    return sorted(
        x.relative_to(side).as_posix() for x in side.rglob("*")
        if (x.is_symlink() or not x.is_dir()) and x.name != FINDER_FILE
    )


def strangers(folder: Path) -> bool:
    """Whether `folder` holds anything; a .DS_Store counts for nothing."""
    return any(p.name != FINDER_FILE for p in folder.iterdir())

FORM: int = 2
FIRST_FORM: int = 2  # the lowest with a marker and first lines
NO_NUMBER: int = sys.maxsize  # stands for a form that is true, a text or null
KIT: str = "0.3.10"  # in the marker: every older rk stops at it
READ_ME: str = (  # for who opens a week's file
    "one line per change, the newest last; rk writes this file, nobody edits it"
)
WEEK_RE: re.Pattern[str] = re.compile(r"(\d{4})/\d{2}-W(\d{2})-ledger\.jsonl")

BOM: bytes = b"\xef\xbb\xbf"  # an editor may put it first
FORM_MARK: bytes = b'"ev": "form"'  # in every marker line


@dataclass(frozen=True)
class Marker:
    """What the marker or the first line of a week's file says: the project of the
    ledger and the form of its files."""

    project: str
    form: int


@dataclass(frozen=True)
class Fault:
    """What is wrong with the first line of a file, and whether its lines count."""

    why: str
    counts: bool


# ---- the names and the two fixed lines ----------------------------------------------
def week_name(ts: str) -> str:
    """The file of a line's time, below pm/ledger/: by the date as it is written there,
    whatever the zone, so that every computer picks the same one."""
    day: date = date.fromisoformat(ts[:10])
    thursday: date = day + timedelta(days=4 - day.isoweekday())
    week: int = day.isocalendar()[1]
    return f"{thursday.year:04d}/{thursday.month:02d}-W{week:02d}-ledger.jsonl"


def head(project: str, name: str) -> bytes:
    """The first line of the week's file `name`: the same bytes on every computer, so
    that git merges two of them into one."""
    m: re.Match[str] | None = WEEK_RE.fullmatch(name)
    assert m is not None, name
    year, week = int(m[1]), int(m[2])
    monday: date = date.fromisocalendar(year, week, 1)
    # the calendar ends inside the last week of the year 9999
    last: date = monday + timedelta(days=min(6, (date.max - monday).days))
    line: dict[str, object] = {
        "ledger": project,  # stays the first: `_heads` finds the line by it
        "form": FORM,
        "week": f"{year:04d}-W{week:02d}",
        "days": f"{monday} to {last}",
        "read me": READ_ME,
    }
    return json.dumps(line).encode("ascii") + b"\n"


def marker(project: str, form: int = FORM) -> bytes:
    """The one line of pm/ledger.jsonl: the same bytes on every computer."""
    line: dict[str, object] = {
        "ts": "2027-01-01T00:00:00+00:00",
        "who": "rk",
        "ev": "form",
        "id": "E-1",
        "f": {
            "form": form,
            "ledger": project,
            "read me": f"the ledger is in {FOLDER}/, one file per week",
        },
        "kit": KIT,
    }
    return json.dumps(line).encode("ascii") + b"\n"


def _form_fields(raw: bytes) -> Iterator[dict[str, object]]:
    """The fields of every marker line in `raw` that can be read."""
    at: int = raw.find(FORM_MARK)
    while at >= 0:
        end: int = raw.find(b"\n", at)
        end = len(raw) if end < 0 else end
        try:
            line: object = json.loads(raw[raw.rfind(b"\n", 0, at) + 1:end])
        except ValueError:  # half a line
            line = None
        if isinstance(line, dict) and line.get("ev") == "form":
            f: object = line.get("f")
            if isinstance(f, dict):
                yield f
        at = raw.find(FORM_MARK, end)


def _number(said: dict[str, object]) -> int:
    """The form that the fields `said` of a marker or a first line give, FIRST_FORM when
    they give none or a lower one; what is no number counts as one of a later rk."""
    form: object = said.get("form", FIRST_FORM)
    if isinstance(form, bool) or not isinstance(form, int):
        return NO_NUMBER
    return max(form, FIRST_FORM)


def _refuse_newer(form: int) -> None:
    """Refuses a ledger with a form that only a newer rk reads."""
    if form > FORM:
        it: str = "a form that is no number" if form == NO_NUMBER else f"form {form}"
        raise ledger.errors.LedgerError(
            f"this ledger has {it}, this rk reads up to form {FORM}: "
            "update research-kit"
        )


def marker_of(raw: bytes) -> Marker | None:
    """The marker among the lines of pm/ledger.jsonl, wherever it stands (git puts other
    lines before and after it when it joins two sides); of several the one with the
    highest form; None without one. Refuses a ledger when any of them has a higher form
    than this rk reads."""
    found: Marker | None = None
    for f in _form_fields(raw):
        form: int = _number(f)
        _refuse_newer(form)
        project: object = f.get("ledger")
        if isinstance(project, str) and (found is None or form > found.form):
            found = Marker(project, form)
    return found


def _heads(data: bytes) -> list[Marker]:
    """What the first lines in `data` say, in their order. Such a line may stand
    anywhere: git may put lines before it."""
    out: list[Marker] = []
    for line in data.split(b"\n"):
        if b'"ledger"' not in line[:40] or b'"ev"' in line:
            continue
        try:
            said: dict[str, object] = json.loads(line.removeprefix(BOM))
            out.append(Marker(str(said["ledger"]), _number(said)))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def projects(data: bytes) -> list[str]:
    """The projects that the first lines in `data` name, in their order."""
    return [x.project for x in _heads(data)]


def names_project(data: bytes, project: str) -> bool:
    """A first line in `data` names `project`. Refuses the whole ledger when such a line
    has a higher form than this rk reads."""
    forms: list[int] = [x.form for x in _heads(data) if x.project == project]
    _refuse_newer(max(forms, default=FORM))
    return bool(forms)


# ---- the files ----------------------------------------------------------------------
def _unreadable(e: OSError) -> None:
    """Raises what kept a folder from being listed, unless it is not there."""
    if not isinstance(e, FileNotFoundError):
        raise e


def stats(
    repo: Path, rel: str = ledger.constants.DIR_REL
) -> dict[str, tuple[int, int]]:
    """Each *.jsonl below pm/ledger/, or the folder `rel` that it was moved to, but none
    whose name or folder starts with a dot: its name there, with /, and its size and
    time of the last change in ns. Refuses a folder that may not be read: its weeks
    would be gone without a word."""
    root: Path = repo / rel
    out: dict[str, tuple[int, int]] = {}
    for folder, dirs, names in os.walk(root, onerror=_unreadable):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in names:
            if name.startswith(".") or not name.endswith(".jsonl"):
                continue
            path: Path = Path(folder, name)
            try:
                st: os.stat_result = path.stat()
            except FileNotFoundError:  # moved away since the folder was listed
                continue
            out[path.relative_to(root).as_posix()] = st.st_size, st.st_mtime_ns
    return out


def fault(data: bytes, project: str, name: str) -> Fault | None:
    """What is wrong with the file `name` that holds `data`; None when it belongs to
    `project`. A week's file without a readable first line counts all the same, a copy
    without one does not. A first line that still reads but has a spoiled byte in the
    project id is named as another project's and not counted. Refuses the whole ledger
    when a first line of `project` has a higher form than this rk reads."""
    if names_project(data, project) or not data.strip():
        return None
    if projects(data):
        return Fault("it belongs to another project", counts=False)
    if WEEK_RE.fullmatch(name):
        return Fault("its first line is damaged or gone", counts=True)
    return Fault("it does not say which project it belongs to", counts=False)

REPLACED: str = (
    f"{ledger.constants.LEDGER_REL} was replaced meanwhile (by git or a sync service): "
    "nothing was written; run the command again"
)


def files(repo: Path) -> list[Path]:
    """The files that hold the ledger, for those who ask for size and time only: of
    weekly files every one, a sync service's second copies too."""
    main: Path = repo / ledger.constants.LEDGER_REL
    folder: Path = repo / ledger.constants.DIR_REL
    try:
        return [main, *(folder / name for name in sorted(week_files(repo)))]
    except ledger.errors.LedgerError:  # who reads the ledger says it
        return [main]


def week_files(repo: Path) -> dict[str, tuple[int, int]]:
    """The files of a weekly ledger with their size and time
    (`persistence.jsonl.weekly.stats`).
    Refuses a folder that cannot be read, with its path and the reason."""
    try:
        return stats(repo)
    except OSError as err:
        raise Unreadable(err) from None


def week_names(repo: Path) -> list[str]:
    """The names of the weeks' files, without second copies of them."""
    return [x for x in sorted(week_files(repo)) if WEEK_RE.fullmatch(x)]


def lines_here(repo: Path, names: Iterable[str]) -> Iterator[bytes]:
    """The lines of the weeks' files `names`, those of them that are there."""
    for name in names:
        try:
            data: bytes = (repo / FOLDER / name).read_bytes()
        except FileNotFoundError:
            continue
        yield from lines_in(data)


# ---- whose a file is ----------------------------------------------------------------
def is_ours(repo: Path, project: str, raw: bytes) -> bool:
    """The file `raw` is of this project: it says so, or it has a line in common with
    the weeks' files. The project id alone would refuse an old file of this project
    that has an earlier line, from a computer whose clock was behind."""
    mark: Marker | None = marker_of(raw)
    if names_project(raw, project) or mark and mark.project == project:
        return True
    own: set[bytes] = {jsonl.line.without_ids(x) for x in lines_in(raw)}
    return bool(own) and any(
        jsonl.line.without_ids(x) in own for x in lines_here(repo, week_names(repo))
    )


def named_projects(repo: Path) -> set[str]:
    """The projects that the first lines of the weekly files name."""
    return {
        x for name in week_files(repo)
        for x in projects((repo / FOLDER / name).read_bytes())
    }


def _is_same_project(repo: Path, raw: bytes) -> bool:
    """The old ledger `raw` is of the project whose weekly files are here."""
    return any(is_ours(repo, x, raw) for x in named_projects(repo)) or (
        v0_3_9_to_v0_3_10.old_ledger.guessed_project(raw) in named_projects(repo)
    )


def refuse_foreign(repo: Path, raw: bytes) -> None:
    """Refuses the file `raw` in the place of the marker unless it is this project's."""
    if not _is_same_project(repo, raw):
        raise ledger.errors.LedgerError(
            TWO_PROJECTS
            if v0_3_9_to_v0_3_10.old_ledger.guessed_project(raw)
            else DAMAGED
        )


def form_of(repo: Path) -> int | None:
    """The form of the ledger: the highest number that its marker or one of its weekly
    files says, 1 for one in one file, None when nothing says it. Refuses a higher one
    than this rk reads. It reads every weekly file whole, for who writes or moves files
    without the index, which looks at each file once."""
    path: Path = repo / FILE
    try:
        raw: bytes = path.read_bytes() if path.is_file() else b""
        mark: Marker | None = marker_of(raw)
        names: list[str] = sorted(week_files(repo))
        if mark is None and not names:
            return 1 if path.is_file() else None
        heads: list[Marker] = [
            x for name in names for x in _heads((repo / FOLDER / name).read_bytes())
        ]
    except OSError as err:
        raise Unreadable(err) from None
    forms: list[int] = [
        x.form for x in heads if mark is None or x.project == mark.project
    ]
    forms += [mark.form] if mark is not None else []
    _refuse_newer(max(forms, default=FORM))
    return max(forms, default=None)


def weekly(repo: Path) -> str:
    """The project of the ledger, as the marker in pm/ledger.jsonl says it. Refuses a
    file that cannot be read, with the path and the reason, and what `check` refuses."""
    try:
        raw: bytes = (repo / FILE).read_bytes()
    except OSError as err:
        if isinstance(err, FileNotFoundError):
            check(repo, b"")
        raise Unreadable(err) from None
    check(repo, raw)
    mark: Marker | None = marker_of(raw)
    assert mark is not None  # else `check` has refused it
    return mark.project


def file_error(err: OSError) -> str:
    """The file and the reason, as a message starts with them."""
    return f"{err.filename or ledger.constants.LEDGER_REL}: {err.strerror or err}"


class Unreadable(ledger.errors.LedgerError):
    """The refusal when a file or the folder of the ledger cannot be read."""

    def __init__(self, err: OSError) -> None:
        """Keeps `err`: a write says of it that nothing was written."""
        super().__init__(f"{file_error(err)}: rk cannot read the ledger")
        self.err: OSError = err
