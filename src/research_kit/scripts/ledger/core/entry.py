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

# the fields of which a new line says only what comes and what goes (`parted`): those of
# several items, and those that get one more line at their end
PARTED: tuple[str, ...] = (
    *LIST_FIELDS, "files", "changes", "fixes", "rests_on", ledger.constants.DROPPED,
    "signed_off",
)
ADDED_TO: tuple[str, ...] = ("note", "corrections", ledger.constants.ANSWERS)
# the fields of one value, to which nothing can be added
SINGLE: tuple[str, ...] = (
    "type", "title", "status", "owner", "stage", "branch", "queue", "date", "pin",
    "imported",
)
# all fields that hold a text, or yes and no: a list in one of them cannot be read
TEXTS: tuple[str, ...] = (
    *STR_FIELDS, *SINGLE, *ADDED_TO,
    *(x for x in ledger.constants.STAGE_FIELDS if x != "signed_off"),
    "reason", "checked", "because", "rejected", "then", "carries_on", "next", "follows",
    "supersedes", "superseded_by", "legacy_id", "milestone", "source", "result_key",
    "check_key", "was", "old_commits",
)
# in a new line until it is written (`parted`): the items that a command named for a
# list, and a whole text that is to replace the one before
TYPED: str = "typed"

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
    A field that `Entry` has no place for goes into `extra`, one that this rk does not
    know as a text, whatever it holds."""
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
        elif key in TEXTS or key in PARTED:
            raise ledger.errors.bad_line(n, f"field {key} must be a string or boolean")
        else:
            e.extra[key] = core.change.as_text(val)


def _check_files(val: object, n: int) -> list[dict[str, object]]:
    """The `files` field of an event: a list of {path, old, status, add, del,
    commit} (add and del ints, -1 for a binary file); a bad shape is refused. What a
    newer rk may add: a key that is not known is left out, another status reads as M."""
    if not isinstance(val, list):
        raise ledger.errors.bad_line(n, "field files must be a list of file objects")
    if not all(map(_is_file, val)):
        raise ledger.errors.bad_line(
            n, f"field files: each file needs {', '.join(FILE_KEYS)} "
            "(add and del integers)"
        )
    return [
        {
            k: "M" if k == "status" and x[k] not in FILE_STATUSES else x[k]
            for k in FILE_KEYS
        }
        for x in val
    ]


def _is_file(x: object) -> bool:
    """Whether `x` has all that a row of `files` needs."""
    return (
        isinstance(x, dict)
        and set(x) >= set(FILE_KEYS)
        and all(isinstance(x[k], str) for k in ("path", "old", "status", "commit"))
        and all(isinstance(x[k], int) and not isinstance(x[k], bool)
                for k in ("add", "del"))
    )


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


def unread_parts(ev: core.change.Event) -> list[str]:
    """The fields that the line `ev` adds to or takes from in a way that this rk cannot
    read: `whole` leaves them as they are. In `less` stands a list, in `more` a list or
    a text; a field of items takes no text, and one that holds a text no list."""
    out: list[str] = []
    for change in ("less", "more"):
        parts: object = ev.get(change, {})
        if not isinstance(parts, dict):
            out.append(change)
            continue
        for key, val in parts.items():
            fits: bool = (
                change == "more" and isinstance(val, str)
                and key not in (*PARTED, *SINGLE)
            )
            if isinstance(val, list):
                fits = key not in TEXTS and (key not in PARTED or all(
                    _is_file(x) if (key, change) == ("files", "more")
                    else isinstance(x, str) for x in val
                ))
            if not fits:
                out.append(key)
    return out


def whole(ev: core.change.Event, e: Entry) -> dict[str, object]:
    """The fields of the entry `e` after the line `ev`: `f` holds whole values, `less`
    and then `more` what is taken from and added to those before."""
    out: dict[str, object] = dict(core.change.fields(ev.get("f")))
    unread: list[str] = unread_parts(ev)
    for change, step in (
        ("less", core.change.without),
        ("more", core.change.joined_value),
    ):
        for key, val in core.change.fields(ev.get(change)).items():
            if key in unread:
                continue
            before: object = out.get(key, vars(e).get(key, e.extra.get(key)))
            after: object = step(before, val, key)
            if after is not None:
                out[key] = after
    return out


def parted(ev: core.change.Event, e: Entry) -> core.change.Event:
    """The new line `ev` about the entry `e` as it is written, so that another computer
    that changes the same field at the same time loses nothing: of the fields in PARTED
    and ADDED_TO only what goes (`less`) and what comes (`more`). What the command named
    (TYPED) comes also when the entry has it: the other computer may just have taken it
    out. A text that does not go on from the one before stays whole, as does one that is
    to replace it. `whole` is the way back."""
    f: dict[str, object] = dict(core.change.fields(ev["f"]))
    typed: dict[str, object] = core.change.fields(ev.get(TYPED))
    less: dict[str, object] = {}
    more: dict[str, object] = {}
    for key in [k for k in {**f, **typed} if k in PARTED]:
        was: object = vars(e).get(key, e.extra.get(key))
        old: list[object] = core.change.items(was)
        new: list[object] = core.change.items(f.pop(key, was))
        left: core.change.Items = core.change.Items(key, new)
        if gone := [core.change.item_key(x, key) for x in old if x not in left]:
            less[key] = gone
        named: core.change.Items = core.change.Items(
            key, core.change.items(typed.get(key))
        )
        if came := [x for x in new if x not in old or x in named]:
            more[key] = came
    for key in [k for k in f if k in ADDED_TO and k not in typed]:
        before: str = str(vars(e).get(key, e.extra.get(key)) or "")
        head: str = f"{before}\n" if before else ""
        text: str = str(f[key])
        if text == before:  # else it would replace what the other computer adds
            del f[key]
        elif text.startswith(head):
            del f[key]
            more[key] = text[len(head):]
    out: core.change.Event = {}
    for k, v in ev.items():  # the parts stand side by side, for who reads the file
        if k == TYPED:
            continue
        out[k] = v
        if k == "f":
            out["f"] = f
            out.update({"less": less} if less else {})
            out.update({"more": more} if more else {})
    return out

Fields = dict[str, object]  # what an event sets, or the event itself
