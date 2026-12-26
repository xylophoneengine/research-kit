"""What an entry is, whatever its type, and how a change is put into it."""

from __future__ import annotations

import re
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field

from research_kit.scripts import ledger
from research_kit.scripts.ledger import core

SENTENCE_RE: re.Pattern[str] = re.compile(r"(.*?)\s*\(([^()]*)\)(\.?)")

STR_FIELDS: tuple[str, ...] = (
    "type", "title", "status", "owner", "stage", "note", "desc", "branch"
)
LIST_FIELDS: tuple[str, ...] = ("links", "refs", "commits")

FILE_STATUSES: tuple[str, ...] = ("A", "M", "D", "R")
FILE_KEYS: tuple[str, ...] = ("path", "old", "status", "add", "del", "commit")


@dataclass
class Entry:
    """One entry of the ledger as its lines have made it."""

    id: str
    type: str
    title: str
    status: str
    owner: str
    stage: str
    note: str
    links: list[str]
    refs: list[str]
    created: str
    updated: str
    extra: dict[str, str | bool]
    lines: list[int]
    started: str = ""  # ts of the newest event that set status running
    desc: str = ""  # for humans: full sentences (DB-89); `note` is the agent trace
    # files a task changed (DB-89): {path, old, status A/M/D/R, add, del, commit}
    files: list[dict[str, object]] = field(default_factory=list)
    branch: str = ""  # the task branch the files were read from
    commits: list[str] = field(default_factory=list)  # short hashes
    claim: str = ""  # an open stage: the session id that claims it (D-153)
    unclaimed: str = ""  # an open stage rk stage-unclaim freed: the old holder

# every entry by its id; persistence.reading.load gives one to read
State = Mapping[str, Entry]
Folding = MutableMapping[str, Entry]  # a state that lines are being put into


# ---- ids in the texts of an entry ---------------------------------------------------
def ids_of(then: object) -> list[str]:
    """The ids of a decision's `then`; [] for "later: ...", "nothing: ..." or none."""
    ids: list[str] = str(then).split(", ")
    return ids if all(ledger.constants.ID_RE.match(i) for i in ids) else []


def records_match(sentence: str) -> re.Match[str] | None:
    """SENTENCE_RE on one line of a stage's `result` that ends with its records, "...
    released (T-5, D-3)": group 2 holds their ids; None without such a list."""
    m: re.Match[str] | None = SENTENCE_RE.fullmatch(sentence)
    if m is None or not m[1]:
        return None
    ids: list[str] = [x.strip() for x in m[2].split(",")]
    return m if all(ledger.constants.ID_RE.match(x) for x in ids) else None


def numbers_before(e: Entry, at: float = 0.0) -> list[str]:
    """The numbers that entry `e` had at the time `at` (in seconds) and has no more: []
    for one that never moved or had moved by then (`renumbered`)."""
    numbers, _, until = str(e.extra.get("was", "")).partition(" until ")
    return (
        numbers.split(", ") if at < (core.change.time_of({"ts": until}) or 0.0) else []
    )


def checked_line(n: int, ev: core.change.Event) -> tuple[str, str, dict[str, object]]:
    """(time, id, fields) of a line; refuses one that no rk of this version writes."""
    ts, who, kind, eid, f = (ev.get(k) for k in ("ts", "who", "ev", "id", "f"))
    if not (
        isinstance(ts, str)
        and isinstance(who, str)
        and isinstance(eid, str)
        and isinstance(f, dict)
    ):
        raise ledger.errors.bad_line(n, "needs string ts, who, id and an object f")
    if kind not in core.change.EVENTS:
        raise ledger.errors.bad_line(n, f"unknown ev {kind!r}", ledger.errors.NEWER)
    if not ledger.constants.ID_RE.match(eid):
        raise ledger.errors.bad_line(n, f"bad id {eid!r}")
    status: object = f.get("status")
    if status is not None and status not in ledger.constants.STATUSES:
        raise ledger.errors.bad_line(n, f"unknown status {status!r}")
    return ts, eid, f


def added_entry(
    state: Folding, n: int, ts: str, eid: str, f: dict[str, object]
) -> Entry:
    """A new, empty entry in `state`; refuses a number that is taken and an add
    without what every entry has."""
    if eid in state:
        raise ledger.errors.DuplicateId(
            f"{ledger.constants.LEDGER_REL}: duplicate id {eid}: lines "
            f"{state[eid].lines[0]} and {n}; {ledger.errors.fix_hint()}"
        )
    if not (
        isinstance(f.get("type"), str)
        and isinstance(f.get("title"), str)
        and f.get("status") is not None
    ):
        raise ledger.errors.bad_line(n, "an add needs type, title and status")
    state[eid] = Entry(eid, "", "", "", "", "", "", [], [], ts, ts, {}, [])
    return state[eid]


def apply_fields(e: Entry, f: dict[str, object], n: int) -> None:
    """Puts the fields `f` of line `n` into `e`; refuses a value of the wrong type.
    A field that `Entry` has no place for goes into `extra`."""
    for key, val in f.items():
        if key in STR_FIELDS:
            if not isinstance(val, str):
                raise ledger.errors.bad_line(n, f"field {key} must be a string")
            setattr(e, key, val)
        elif key in LIST_FIELDS:
            if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
                raise ledger.errors.bad_line(
                    n, f"field {key} must be a list of strings"
                )
            setattr(e, key, [str(v) for v in val])
        elif key == "files":
            e.files = _check_files(val, n)
        elif isinstance(val, (str, bool)):
            e.extra[key] = val
            if key == "date" and isinstance(val, str):
                e.created = val
        else:
            raise ledger.errors.bad_line(n, f"field {key} must be a string or boolean")


def _check_files(val: object, n: int) -> list[dict[str, object]]:
    """The `files` field of an event: a list of {path, old, status, add, del,
    commit} (add and del ints, -1 for a binary file); a bad shape is refused."""
    if not isinstance(val, list):
        raise ledger.errors.bad_line(n, "field files must be a list of file objects")
    for x in val:
        if not (
            isinstance(x, dict)
            and set(x) == set(FILE_KEYS)
            and all(isinstance(x[k], str) for k in ("path", "old", "commit"))
            and x["status"] in FILE_STATUSES
            and all(isinstance(x[k], int) and not isinstance(x[k], bool)
                    for k in ("add", "del"))
        ):
            raise ledger.errors.bad_line(
                n, f"field files: each file needs {', '.join(FILE_KEYS)} "
                "(status A, M, D or R; add and del integers)"
            )
    return [dict(x) for x in val]


def later(ts: str, than: str) -> bool:
    """Whether the time `ts` is after `than`. By the instant, not the text: a line
    older than the add (`by_time`) may come from another time zone."""
    at: float | None = core.change.time_of({"ts": ts})
    was: float | None = core.change.time_of({"ts": than})
    return ts > than if at is None or was is None else at > was


def sid_token(sid: str) -> str:
    """The short token of session id `sid` (D-497; hook/base.py has a copy, D-288): an
    opencode id (`ses_` and 8 or more letters or digits) gives its last 8 characters,
    its random tail (its head, `ses_` and 4 slow-changing ones, is the same for every
    session of a day); any other id its first 8 (Claude Code, Codex: unchanged)."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def is_open(e: Entry) -> bool:
    """Stored: what checks decide on (drop, stage-close, start, records)."""
    return e.status in ledger.constants.OPEN_STATUSES


def is_imported(e: Entry) -> bool:
    """Whether `e` is history that was written elsewhere (rk import)."""
    return e.extra.get("imported") is True


def cut_note(note: str) -> str:
    """The first line of a note that is not empty, at most 60 characters of it."""
    return note.splitlines()[0][:60]


def union(old: list[str], new: list[str]) -> list[str]:
    """`old` and then what only `new` has, each once."""
    return list(dict.fromkeys([*old, *new]))


def whole(ev: core.change.Event, e: Entry) -> dict[str, object]:
    """The fields of the entry `e` after the line `ev`: `f` holds whole values, `less`
    and then `more` what is taken from and added to those before."""
    out: dict[str, object] = dict(core.change.fields(ev.get("f")))
    for change, step in (
        ("less", core.change.without),
        ("more", core.change.joined_value),
    ):
        for key, val in core.change.fields(ev.get(change)).items():
            before: object = out.get(key, vars(e).get(key, e.extra.get(key)))
            after: object = step(before, val)
            if after is not None:
                out[key] = after
    return out

Fields = dict[str, object]  # what an event sets, or the event itself
