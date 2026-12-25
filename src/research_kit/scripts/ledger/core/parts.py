"""The names and lines of a ledger kept as one file per ISO 8601 week.

A part of the ledger store: __init__.py lists all of them.

pm/ledger/<year>/<month>-W<week>-ledger.jsonl, year and month those of the week's
Thursday. Every *.jsonl below pm/ledger/ belongs to the ledger, whatever its name, when
a line in it names this project (`head`). pm/ledger.jsonl holds one line, the marker,
which alone says which form the ledger has. Nothing here writes a file.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from research_kit.scripts.ledger import core

DIR_REL: str = "pm/ledger"
FORM: int = 2
KIT: str = "0.3.10"  # in the marker: every older rk stops at it
READ_ME: str = (  # for who opens a week's file
    "one line per change, the newest last; rk writes this file, nobody edits it"
)
WEEK_RE: re.Pattern[str] = re.compile(r"(\d{4})/\d{2}-W(\d{2})-ledger\.jsonl")
IDS: bytes = b', "ids": {'
SUM: bytes = b', "sum": "'
SUM_LEN: int = len(SUM) + 8 + 2  # the digits, then `"}`
BOM: bytes = b"\xef\xbb\xbf"  # an editor may put it first


@dataclass(frozen=True)
class Marker:
    """What the marker says: the project of the ledger and the form of its files."""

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
    return f"{thursday.year}/{thursday.month:02d}-W{week:02d}-ledger.jsonl"


def head(project: str, name: str) -> bytes:
    """The first line of the week's file `name`: the same bytes on every computer, so
    that git merges two of them into one."""
    m: re.Match[str] | None = WEEK_RE.fullmatch(name)
    assert m is not None, name
    year, week = int(m[1]), int(m[2])
    monday: date = date.fromisocalendar(year, week, 1)
    line: dict[str, str] = {
        "ledger": project,
        "week": f"{year}-W{week:02d}",
        "days": f"{monday} to {monday + timedelta(days=6)}",
        "read me": READ_ME,
    }
    return json.dumps(line).encode("ascii") + b"\n"


def marker(project: str) -> bytes:
    """The one line of pm/ledger.jsonl: the same bytes on every computer."""
    line: dict[str, object] = {
        "ts": "2027-01-01T00:00:00+00:00", "who": "rk", "ev": "form", "id": "E-1",
        "f": {
            "form": FORM, "needs": FORM, "ledger": project,
            "read me": f"the ledger is in {DIR_REL}/, one file per week",
        },
        "kit": KIT,
    }
    return json.dumps(line).encode("ascii") + b"\n"


def marker_of(raw: bytes) -> Marker | None:
    """The marker among the lines of pm/ledger.jsonl, wherever it stands (a git merge
    with a computer that had the old rk puts old lines around it); None without one.
    Refuses a ledger that needs a newer rk."""
    at: int = raw.find(b'"ev": "form"')
    if at < 0:
        return None
    line: bytes = raw[raw.rfind(b"\n", 0, at) + 1:].split(b"\n", 1)[0]
    try:
        f: object = json.loads(line)["f"]
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(f, dict):
        return None
    needs: object = f.get("needs", FORM)
    if not isinstance(needs, int) or needs > FORM:
        raise core.model.LedgerError(
            f"this ledger has form {needs}, this rk reads up to form {FORM}: "
            "update research-kit"
        )
    project: object = f.get("ledger")
    form: object = f.get("form")
    if not isinstance(project, str) or not isinstance(form, int):
        return None
    return Marker(project, form)


def projects(data: bytes) -> list[str]:
    """The projects that the first lines in `data` name, in their order. Such a line may
    stand anywhere: git may put lines before it."""
    out: list[str] = []
    for line in data.split(b"\n"):
        if b'"ledger"' not in line[:40] or b'"ev"' in line:
            continue
        try:
            out.append(str(json.loads(line.removeprefix(BOM))["ledger"]))
        except (ValueError, KeyError, TypeError):
            continue
    return out


# ---- the files ----------------------------------------------------------------------


def stats(repo: Path) -> dict[str, tuple[int, int]]:
    """Each *.jsonl below pm/ledger/, but none whose name or folder starts with a dot:
    its name there, with /, and its size and time of the last change in ns."""
    root: Path = repo / DIR_REL
    out: dict[str, tuple[int, int]] = {}
    for folder, dirs, names in os.walk(root):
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
    `project`. A week's file without a readable first line counts all the same: else one
    bad byte hides a week. A copy without one does not."""
    named: list[str] = projects(data)
    if project in named or not data.strip():
        return None
    if named:
        return Fault("it belongs to another project", counts=False)
    if WEEK_RE.fullmatch(name):
        return Fault("its first line is damaged or gone", counts=True)
    return Fault("it does not say which project it belongs to", counts=False)


# ---- a line: its ids and its sum ----------------------------------------------------


def old_id(ev: core.model.Event) -> str:
    """The id of an old entry, from its add line `ev`: the line_key that line had in the
    old form, so that every computer comes to the same one."""
    return core.model.line_key({k: v for k, v in ev.items() if k not in ("ids", "sum")})


def line_ids(ev: core.model.Event) -> dict[str, str]:
    """The id of each number that the line `ev` names; empty for a line without."""
    ids: object = ev.get("ids")
    if not isinstance(ids, dict):
        return {}
    return {str(k): v for k, v in ids.items() if isinstance(v, str)}


def with_ids(line: bytes, ids: dict[str, str]) -> bytes:
    """The old line `line`, without its line end, with `ids` as its last field."""
    return line[:-1] + IDS[:-1] + json.dumps(ids).encode("ascii") + b"}"


def without_ids(line: bytes) -> bytes:
    """An old line as the old rk wrote it, letter for letter; a line whose last field is
    not `ids` was written since and stays as it is."""
    at: int = line.rfind(IDS)
    if at < 0 or line.find(b"}", at) != len(line) - 2:
        return line
    return line[:at] + b"}"


def _digest(before: bytes) -> bytes:
    """The sum over all of a line that stands before its `sum`."""
    return hashlib.sha256(before).hexdigest()[:8].encode("ascii")


def summed(ev: core.model.Event) -> bytes:
    """The new line `ev` as it is written, without its line end: `sum` last."""
    plain: core.model.Event = {k: v for k, v in ev.items() if k != "sum"}
    text: bytes = json.dumps(plain).encode("ascii")
    return text[:-1] + SUM + _digest(text[:-1]) + b'"}'


def sum_fits(line: bytes) -> bool | None:
    """Whether the `sum` of `line` fits (False: somebody changed it); None for a line
    without one, as every old line is."""
    if line[-SUM_LEN:-SUM_LEN + len(SUM)] != SUM:
        return None
    return line[-10:-2] == _digest(line[:-SUM_LEN])


# ---- what a line says ---------------------------------------------------------------


def unknown_kind(ev: core.model.Event) -> str:
    """The kind of line `ev` when this rk does not know it, else ""."""
    kind: str = str(ev.get("ev"))
    return "" if kind in core.model.EVENTS else kind


def _fields(val: object) -> dict[str, object]:
    """`val` when it is a set of fields, else none: a later rk may write otherwise."""
    return val if isinstance(val, dict) else {}


def _key(item: object) -> str:
    """What makes an item of a list the same one: the path of a file, else itself."""
    return str(item.get("path")) if isinstance(item, dict) else str(item)


def _without(before: object, gone: object) -> object:
    """The list `before` minus the items `gone`; anything else stays as it is."""
    if not isinstance(before, list) or not isinstance(gone, list):
        return before
    drop: set[str] = {_key(x) for x in gone}
    return [x for x in before if _key(x) not in drop]


def _with(before: object, new: object) -> object:
    """`before` with `new` added: text at its end, items of a list once each (a file
    replaces the one of its path), so the same link from two computers counts once."""
    if isinstance(new, str):
        return str(before or "") + new
    if not isinstance(new, list):
        return before
    old: list[object] = before if isinstance(before, list) else []
    return list({_key(x): x for x in [*old, *new]}.values())


def whole(ev: core.model.Event, e: core.model.Entry) -> dict[str, object]:
    """The fields of the entry `e` after the line `ev`: `f` holds whole values, `less`
    and then `more` what is taken from and added to those before."""
    out: dict[str, object] = dict(_fields(ev.get("f")))
    for change, step in (("less", _without), ("more", _with)):
        for key, val in _fields(ev.get(change)).items():
            before: object = out.get(key, vars(e).get(key, e.extra.get(key)))
            after: object = step(before, val)
            if after is not None:
                out[key] = after
    return out
