"""What an entry is, its events folded, how an id is found.

A part of the ledger store: __init__.py lists all of them.

A ledger is a list of lines, each an event: an entry is added, changed, claimed or gets
another number. `fold` makes the entries out of them. What the numbers in a line mean
once two computers have used one twice is worked out before that, in clashes.py.
"""

from __future__ import annotations

import difflib
import functools
import hashlib
import itertools
import json
import math
import os
import re
import string
import subprocess
import time
from collections.abc import Iterable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path, PurePath

from research_kit.scripts import constants, harness, ledger, windows
from research_kit.scripts.ledger import core

WIN_REPLACE_TRIES: int = 40  # about 2 s for an editor or scanner to let go
# the `ev` values fold knows
EVENTS: tuple[str, ...] = ("add", "set", "claim", "renumber")
TYPE_DECL_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:type ([a-z][a-z0-9-]*) ([A-Z]{1,3}) -->$"
)
UID_RE: re.Pattern[str] = re.compile(r"^[0-9a-f]{16}\Z")  # the lasting id of an entry
CHECK_FIELDS: tuple[str, ...] = ("result_check", "check_by", "check_key", "unchecked")
SENTENCE_RE: re.Pattern[str] = re.compile(r"(.*?)\s*\(([^()]*)\)(\.?)")
VERSION_RE: re.Pattern[str] = re.compile(
    r"(\d+(?:\.\d+)*)(?:([+-])([0-9A-Za-z.-]+))?"
)
HINT: str = (
    "fix the line by hand outside Claude (agents' edits of the ledger are blocked)"
)
HINT_AGENT: str = (  # off Claude Code (DB-251, D-489): `fix_hint`
    "fix the line by hand, outside the agent (agents' edits of the ledger are blocked)"
)
NEWER: str = "a newer research-kit may have written it: update the plugin"  # D-217
STR_FIELDS: tuple[str, ...] = (
    "type", "title", "status", "owner", "stage", "note", "desc", "branch"
)
LIST_FIELDS: tuple[str, ...] = ("links", "refs", "commits")
FILE_STATUSES: tuple[str, ...] = ("A", "M", "D", "R")
FILE_KEYS: tuple[str, ...] = ("path", "old", "status", "add", "del", "commit")
SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[3] / "VERSION"
VIBE_WALK_MAX: int = 20  # parent pids `vibe_session` looks at


class LedgerError(Exception):
    """User-facing error; str(e) is the whole message."""


class DuplicateId(LedgerError):
    """Two entries with one number: two computers logged it before a sync (D-642)."""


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


State = Mapping[str, Entry]  # every entry by its id; core.store.load gives one to read
Folding = MutableMapping[str, Entry]  # a state that lines are being put into
Event = dict[str, object]  # what one line of the ledger holds
Line = tuple[int, Event]  # an event and its line number in the file


# ---- where the ledger is ------------------------------------------------------------


def _worktree_main(gitdir: PurePath) -> PurePath | None:
    """<main> when `gitdir` is <main>/.git/worktrees/<name>; else None, also for a
    path below <name> (a submodule in a worktree)."""
    trees: PurePath = gitdir.parent
    if trees.name != "worktrees" or trees.parent.name != ".git":
        return None
    return trees.parent.parent


def main_checkout(d: Path) -> Path:
    """The main checkout when `d` is a git worktree whose main checkout holds the
    ledger (`.git` file -> <main>/.git/worktrees/<name>, nothing below it); else
    `d`, e.g. for a submodule, also one inside a worktree. Never runs git."""
    git: Path | None = _git_file(d)
    main: PurePath | None = _worktree_main(git) if git else None
    if main and (Path(main) / ledger.constants.LEDGER_REL).is_file():
        return Path(main)
    return d


def _git_file(d: Path) -> Path | None:
    """The git folder that the `.git` file in `d` names; None without such a file."""
    git: Path = d / ".git"
    if not git.is_file():
        return None
    try:
        text: str = git.read_text(encoding="utf-8")
        m: re.Match[str] | None = re.match(r"gitdir:[ \t]*(\S.*)", text)
        return (d / m.group(1).strip()).resolve() if m else None
    except (OSError, ValueError):  # not UTF-8, or no path, e.g. a NUL byte in it
        return None


def git_folder(repo: Path) -> Path | None:
    """The git folder of the checkout that `repo` is in, also as a folder below its
    top; None outside git. Never runs git."""
    for d in (repo, *repo.parents):
        if (d / ".git").is_dir():
            return d / ".git"
        if os.path.lexists(d / ".git"):  # a linked worktree or a submodule
            return _git_file(d)
    return None


def find_repo(start: Path, explicit: bool = False) -> Path:
    """Dir holding pm/ledger.jsonl: `start` itself, or (not explicit) a parent.

    Not explicit: in a git worktree, the main checkout's ledger is the one used,
    also when the worktree has no pm/ (local-only: pm/ is not in git).
    """
    start = start.resolve()
    folders: list[Path] = [start] if explicit else [start, *start.parents]
    for d in folders:
        if (d / ledger.constants.LEDGER_REL).is_file():
            return d if explicit else main_checkout(d)
    if not explicit:  # the nearest git root: a worktree?
        top: Path | None = next(
            (d for d in folders if os.path.lexists(d / ".git")), None
        )
        if top is not None and (main := main_checkout(top)) != top:
            return main
    where: str = "" if explicit else " or above"
    raise LedgerError(
        f"no {ledger.constants.LEDGER_REL} in {start}{where}; run rk init or pass "
        "--repo"
    )


def cache_folder() -> Path | None:
    """rk's folder in the user's cache: under $XDG_CACHE_HOME when that is absolute,
    else ~/.cache; None without a home."""
    xdg: str = os.environ.get("XDG_CACHE_HOME", "")
    try:
        base: Path = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    except RuntimeError:
        return None
    return base / "research-kit"


# ---- the types of entries -----------------------------------------------------------


def _declared(repo: Path) -> list[tuple[str, str]]:
    """(FILE:LINE, line) of each `<!-- rk:type ...` line in pm/kinds/."""
    kinds: Path = repo / "pm" / "kinds"
    found: list[tuple[str, str]] = []
    for path in sorted(kinds.glob("*.md")) if kinds.is_dir() else []:
        rel: str = path.relative_to(repo).as_posix()
        try:
            text: str = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise LedgerError(f"{rel}: not UTF-8 text; save it as UTF-8") from None
        found += [
            (f"{rel}:{n}", line)
            for n, line in enumerate(text.splitlines(), 1)
            if line.startswith("<!-- rk:type")
        ]
    return found


def own_event(repo: Path) -> str:
    """Where the project declares a type `event` itself ("FILE:LINE declares ..."),
    "" when it does not. That is an ordinary type of its own, and rk's event (D-641)
    does not exist there. A file in pm/kinds/ that cannot be read: nothing counts as
    declared (whoever needs the types gets the error from `known_types`)."""
    try:
        lines: list[tuple[str, str]] = _declared(repo)
    except (OSError, LedgerError):  # LedgerError: not UTF-8
        return ""
    for where, line in lines:
        if line.startswith("<!-- rk:type event "):
            return f"{where} declares {line.rstrip()}"
    return ""


def known_types(repo: Path) -> dict[str, str]:
    """Builtin types plus `<!-- rk:type <name> <PREFIX> -->` lines in pm/kinds/. A
    project may use the name `event` and the prefix E for itself, as before rk had
    them: rk's event then gives way, or takes the prefix EV."""
    types: dict[str, str] = {
        k: v for k, v in ledger.constants.BUILTIN_TYPES.items() if k != "event"
    }
    for where, line in _declared(repo):
        m: re.Match[str] | None = TYPE_DECL_RE.match(line.rstrip())
        if m is None:
            raise LedgerError(
                f"{where}: malformed type declaration {line.strip()!r}; "
                "want <!-- rk:type <name> <PREFIX> -->"
            )
        name, prefix = m.group(1), m.group(2)
        if name in types or prefix in types.values():
            raise LedgerError(
                f"{where}: type '{name}' or prefix '{prefix}' already in use"
            )
        types[name] = prefix
    if "event" not in types:
        free: list[str] = [ledger.constants.BUILTIN_TYPES["event"], "EV"]
        free += [f"EV{c}" for c in string.ascii_uppercase]
        types["event"] = next(p for p in free if p not in types.values())
    return types


def check_type(name: str, types: dict[str, str]) -> str:
    """`name` when it is one of `types`; else refuses it and names the closest one."""
    if name in types:
        return name
    close: list[str] = difflib.get_close_matches(name, list(types), n=1)
    hint: str = f"; did you mean '{close[0]}'?" if close else ""
    raise LedgerError(f"unknown type '{name}'; known: {', '.join(types)}{hint}")


def with_article(typ: str) -> str:
    """A type with its article, for messages."""
    return f"{'an' if typ[0] in 'aeiou' else 'a'} {typ}"


# ---- the kit that wrote a line, and what to do about a bad one ----------------------


@functools.cache
def kit_version() -> str:
    """The kit version from the core's VERSION file; 'unknown' if unreadable."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def _version(v: str) -> tuple[tuple[int, ...], int, int, str] | tuple[()]:
    """A kit version as a key that sorts the way versions do (T-213): the dotted
    numbers first, then `-<suffix>` (a pre-release: below the release), no suffix,
    `+<suffix>` (a build after the release: above it, below the next number); two
    suffixes compare by the number they end in (none = 0), then by text. Returns
    () for a string that is neither form (never compared as newer)."""
    m: re.Match[str] | None = VERSION_RE.fullmatch(v)
    if m is None:
        return ()
    nums: tuple[int, ...] = tuple(map(int, m[1].split(".")))
    rank: int = {"-": 0, None: 1, "+": 2}[m[2]]
    tail: re.Match[str] | None = re.search(r"\d+$", m[3] or "")
    return nums, rank, int(tail[0]) if tail else 0, m[3] or ""


def _is_newer(kit: object) -> bool:
    """Whether `kit`, the stamp of a line, is a version above the one of this rk."""
    mine: tuple[tuple[int, ...], int, int, str] | tuple[()] = _version(
        kit_version())
    return isinstance(kit, str) and bool(mine) and _version(kit) > mine


def fix_hint() -> str:
    """The hand-fix hint of a bad ledger line: HINT (it names Claude) under Claude
    Code only, else HINT_AGENT (DB-251; D-489: none too)."""
    return HINT if harness.detect_loadable() == "claude-code" else HINT_AGENT


def hint_for(kit: object) -> str:
    """The upgrade hint when `kit` (a line's `kit` stamp) is newer than this rk,
    else the plain hand-fix hint (DB-124 m3)."""
    return NEWER if _is_newer(kit) else fix_hint()


def bad_line(n: int, what: str, hint: str | None = None) -> LedgerError:
    """The error of ledger line `n`: what is wrong with it and what to do."""
    return LedgerError(
        f"{ledger.constants.LEDGER_REL}:{n}: {what}; {hint or fix_hint()}"
    )


def _newer_kit(events: list[Line], err: LedgerError) -> None:
    """Raise the clear error when the line `err` names was written by a kit newer
    than this one (its fields may be unknown here); else return."""
    m: re.Match[str] | None = re.match(
        rf"{re.escape(ledger.constants.LEDGER_REL)}:(\d+): ", str(err)
    )
    for n, ev in events:
        if m and n == int(m[1]) and _is_newer(ev.get("kit")):
            raise LedgerError(
                f"{ledger.constants.LEDGER_REL} line {n} was written by kit "
                f"{ev.get('kit')}, newer than this rk ({kit_version()}): update "
                "research-kit, then run rk-sync and rk-doctor"
            ) from None


# ---- the lines of a ledger ----------------------------------------------------------


def numbered_lines(raw: bytes) -> list[Line]:
    """(line number, line) of each line, as they stand in the file. The same line a
    second time does not count: git can write one twice (a merge pull, then a rebase
    pull with lines not committed, D-654). Accepted loss: a change that an older kit
    wrote twice within one second, with another one between, counts once (`_date`
    sees to it that this kit writes no such line)."""
    out: list[Line] = []
    seen: set[bytes] = set()
    raw = raw.removeprefix(b"\xef\xbb\xbf")  # an editor's BOM (bughunt L4)
    for n, bline in enumerate(raw.split(b"\n"), 1):
        bline = bline.strip()
        if not bline or bline in seen:
            continue
        seen.add(bline)
        try:
            obj: object = json.loads(bline.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise bad_line(n, "not a JSON line") from None
        if not isinstance(obj, dict):
            raise bad_line(n, "not a JSON object")
        out.append((n, obj))
    return out


def has_half(val: object) -> bool:
    """Whether a text in `val` holds a half character, which is no valid UTF-8."""
    text: str = json.dumps(val, ensure_ascii=False)
    return ledger.constants.HALF_RE.search(text) is not None


def refuse_half(ev: Event) -> None:
    """Refuses a new line `ev` with a half character in one of its texts."""
    f: object = ev["f"]
    assert isinstance(f, dict)
    for key, val in f.items():
        if has_half(val):
            raise LedgerError(
                f"the {key} of {ev['id']} holds a character that is not valid UTF-8 "
                "(a cut emoji, or a byte of another encoding): nothing was written; "
                "type that text again and repeat the command"
            )


def readable(raw: bytes, events: list[Line]) -> list[Line]:
    """`events` of the ledger `raw` with a ? for each half character, which an older
    kit took. Only after `renumbered`: a line_key is made of the text as written."""
    if not ledger.constants.HALF_LINE_RE.search(raw):
        return events
    lines: list[bytes] = raw.split(b"\n")
    out: list[Line] = []
    for n, ev in events:
        if ledger.constants.HALF_LINE_RE.search(lines[n - 1]) and has_half(ev):
            ev = json.loads(
                ledger.constants.HALF_RE.sub("?", json.dumps(ev, ensure_ascii=False))
            )
        out.append((n, ev))
    return out


def line_key(ev: Event) -> str:
    """A ledger line's name, from its content: the same on every computer. Without
    `on`: the adds of one write may name each other."""
    plain: Event = {k: v for k, v in ev.items() if k != "on"}
    text: str = json.dumps(plain, sort_keys=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def entry_key(add: Event) -> str:
    """The name of the entry that the line `add` made, whatever its number is: what
    `on` of other lines holds of the line_key. A line of weekly files says its id; in
    the old form the line_key counts, since an rk 0.3.9 reads that one too."""
    said: dict[str, str] = core.parts.line_ids(add) if core.parts.in_week(add) else {}
    key: str = said.get(str(add.get("id"))) or line_key(add)
    return key[:ledger.constants.ON_HEX]


def time_of(ev: Event) -> float | None:
    """The time of a line in seconds; None when it cannot be read or has no zone."""
    try:
        at: datetime = datetime.fromisoformat(str(ev.get("ts")))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


def sort_key(ev: Event) -> tuple[float, str]:
    """Sort key: the earlier line first, in the same order on every computer."""
    return time_of(ev) or 0.0, line_key(ev)


def by_time(events: list[Line]) -> list[Line]:
    """The lines in the order of their times, so that of two changes the later one
    counts wherever a git pull put it (D-655). As they stand in the file: lines of
    the same time; one whose time cannot be read, after all above it. A line that is
    older than the add of its entry (a clock that is behind) comes right after the add,
    also when it stands above it; several of them by their own times."""
    last: float = 0.0
    added: dict[str, tuple[float, int]] = {}  # id -> when it was added, and where
    timed: list[tuple[float, int, Line]] = []
    for place, (n, ev) in enumerate(events):
        own: float | None = time_of(ev)
        at: float = last if own is None else own
        last = max(last, at)
        timed.append((at, place, (n, ev)))
        if ev.get("ev") == "add":
            added.setdefault(str(ev.get("id")), (at, place))

    def order(x: tuple[float, int, Line]) -> tuple[float, int, bool, float, int]:
        """Where a line counts: its time and its place; for one that waits for its add
        those of the add, then its own."""
        at, place, (_, ev) = x
        start, first = added.get(str(ev.get("id")), (0.0, 0))
        if at >= start:
            return at, place, False, at, place
        # without a time it comes last: so the same order comes out when the lines are
        # sorted once more, now below their add
        own: float | None = time_of(ev)
        return start, first, True, math.inf if own is None else own, place

    return [x for _, _, x in sorted(timed, key=order)]


# ---- ids in the texts of an entry ---------------------------------------------------


def ids_of(then: object) -> list[str]:
    """The ids of a decision's `then`; [] for "later: ...", "nothing: ..." or none."""
    ids: list[str] = str(then).split(", ")
    return ids if all(ledger.constants.ID_RE.match(i) for i in ids) else []


def then_ids(e: Entry) -> list[str]:
    """The entries that carry decision `e` out; [] for "later", "nothing" or none."""
    return ids_of(e.extra.get("then"))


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
    return numbers.split(", ") if at < (time_of({"ts": until}) or 0.0) else []


# ---- folding: the lines become entries ----------------------------------------------


def fold(events: list[Line], state: Folding | None = None) -> Folding:
    """Fold events into a new state, or into `state` in place when given: in the
    order of their times (`by_time`). A line that fails and was written by a newer
    kit says so (`_newer_kit`)."""
    try:
        return fold_as_given(by_time(events), {} if state is None else state)
    except LedgerError as err:
        _newer_kit(events, err)
        raise


def fold_as_given(events: list[Line], state: Folding) -> Folding:
    """`state` with `events` put into it in the order given; refuses a line that is
    broken or does not fit the lines before it."""
    for n, ev in events:
        ts, eid, f = _checked_line(n, ev)
        entry: Entry | None = _entry_of(state, n, ev, ts, eid, f)
        if entry is None:  # ignored: the entry's age and lines stay (DB-113)
            continue
        if ev["ev"] != "claim":
            apply_fields(entry, _own_fields(entry, f), n)
        if f.get("status") == "running":
            entry.started = ts
        if entry.status != "open":  # stage-close, drop or shelve end a claim
            entry.claim = entry.unclaimed = ""
        if _later(ts, entry.updated):
            entry.updated = ts
        entry.lines.append(n)
    return state


def _checked_line(n: int, ev: Event) -> tuple[str, str, dict[str, object]]:
    """(time, id, fields) of a line; refuses one that no rk of this version writes."""
    ts, who, kind, eid, f = (ev.get(k) for k in ("ts", "who", "ev", "id", "f"))
    if not (
        isinstance(ts, str)
        and isinstance(who, str)
        and isinstance(eid, str)
        and isinstance(f, dict)
    ):
        raise bad_line(n, "needs string ts, who, id and an object f")
    if kind not in EVENTS:
        raise bad_line(n, f"unknown ev {kind!r}", NEWER)
    if not ledger.constants.ID_RE.match(eid):
        raise bad_line(n, f"bad id {eid!r}")
    status: object = f.get("status")
    if status is not None and status not in ledger.constants.STATUSES:
        raise bad_line(n, f"unknown status {status!r}")
    queue: object = f.get("queue")
    if queue is not None:  # a Fraction string, read by plan_queue
        try:
            Fraction(queue if isinstance(queue, str) else "")
        except (ValueError, ZeroDivisionError):
            raise bad_line(
                n, f"bad queue {queue!r}: want a number like 2 or 3/2"
            ) from None
    return ts, eid, f


def _entry_of(
    state: Folding, n: int, ev: Event, ts: str, eid: str, f: dict[str, object]
) -> Entry | None:
    """The entry that a line is about, a new one for an add; None for a line without
    effect. Refuses a change of an entry that is not there."""
    if ev["ev"] == "add":
        return _added(state, n, ts, eid, f)
    if ev["ev"] == "claim":
        return _claim(state, eid, f, n, ev.get("kit"))
    e: Entry | None = state.get(eid)
    if e is None and ev["ev"] != "renumber":  # there its add stands further down
        raise bad_line(n, f"set on unknown id {eid}")
    return e


def _added(state: Folding, n: int, ts: str, eid: str, f: dict[str, object]) -> Entry:
    """A new, empty entry in `state`; refuses a number that is taken and an add
    without what every entry has."""
    if eid in state:
        raise DuplicateId(
            f"{ledger.constants.LEDGER_REL}: duplicate id {eid}: lines "
            f"{state[eid].lines[0]} and {n}; {fix_hint()}"
        )
    if not (
        isinstance(f.get("type"), str)
        and isinstance(f.get("title"), str)
        and f.get("status") is not None
    ):
        raise bad_line(n, "an add needs type, title and status")
    state[eid] = Entry(eid, "", "", "", "", "", "", [], [], ts, ts, {}, [])
    return state[eid]


def _claim(
    state: State, eid: str, f: dict[str, object], n: int, kit: object = None
) -> Entry | None:
    """A claim line (D-153, D-165): session f["session"] takes open stage `eid`;
    its claim on any other stage ends (one stage per session). A claim on a
    stage that is not open has no effect (None: fold skips the line, `updated`
    and `lines` stay; doctor names it, `_ignored_claims`): a union merge of two
    branches can put it after the stage's close (crit1 W3 F2). An empty session
    (rk stage-unclaim, D-217) ends the stage's claim; `unclaimed` keeps the
    holder until the next claim or status change."""
    sess: object = f.get("session")
    if set(f) != {"session"} or not isinstance(sess, str):
        raise bad_line(
            n, 'a claim needs f {"session": <session id>} only', hint_for(kit)
        )
    e: Entry | None = state.get(eid)
    if e is None or e.type != "stage":
        raise bad_line(n, f"claim on {eid}: not a stage")
    if e.status != "open":
        return None
    if not sess:  # a stage that holds no claim keeps `unclaimed` (crit3 m1)
        e.unclaimed, e.claim = e.claim or e.unclaimed, ""
        return e
    for x in state.values():
        if x.claim == sess:
            x.claim = ""
    e.claim, e.unclaimed = sess, ""
    return e


def checks_another(e: Entry, f: dict[str, object]) -> bool:
    """Whether `f` holds verdicts for another draft than the one stage `e` has now: the
    other computer had stored its own meanwhile. Verdicts name their draft by its key
    (`cmd_stage_result`); those of a line that names none count for no draft."""
    return bool(f.get("result_check")) and (
        f.get("check_key") != e.extra.get("result_key", "")
    )


def _own_fields(e: Entry, f: dict[str, object]) -> dict[str, object]:
    """`f` without the verdicts when they are for another draft than `e` has."""
    if not checks_another(e, f):
        return f
    return {k: v for k, v in f.items() if k not in CHECK_FIELDS}


def apply_fields(e: Entry, f: dict[str, object], n: int) -> None:
    """Puts the fields `f` of line `n` into `e`; refuses a value of the wrong type.
    A field that `Entry` has no place for goes into `extra`."""
    for key, val in f.items():
        if key in STR_FIELDS:
            if not isinstance(val, str):
                raise bad_line(n, f"field {key} must be a string")
            setattr(e, key, val)
        elif key in LIST_FIELDS:
            if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
                raise bad_line(n, f"field {key} must be a list of strings")
            setattr(e, key, [str(v) for v in val])
        elif key == "files":
            e.files = _check_files(val, n)
        elif isinstance(val, (str, bool)):
            if key == "signed_off":  # closed on both computers: neither one is lost
                val = ", ".join(union(ids_of(e.extra.get(key)), ids_of(val)))
            e.extra[key] = val
            if key == "date" and isinstance(val, str):
                e.created = val
        else:
            raise bad_line(n, f"field {key} must be a string or boolean")


def _check_files(val: object, n: int) -> list[dict[str, object]]:
    """The `files` field of an event: a list of {path, old, status, add, del,
    commit} (add and del ints, -1 for a binary file); a bad shape is refused."""
    if not isinstance(val, list):
        raise bad_line(n, "field files must be a list of file objects")
    for x in val:
        if not (
            isinstance(x, dict)
            and set(x) == set(FILE_KEYS)
            and all(isinstance(x[k], str) for k in ("path", "old", "commit"))
            and x["status"] in FILE_STATUSES
            and all(isinstance(x[k], int) and not isinstance(x[k], bool)
                    for k in ("add", "del"))
        ):
            raise bad_line(
                n, f"field files: each file needs {', '.join(FILE_KEYS)} "
                "(status A, M, D or R; add and del integers)"
            )
    return [dict(x) for x in val]


def _later(ts: str, than: str) -> bool:
    """Whether the time `ts` is after `than`. By the instant, not the text: a line
    older than the add (`by_time`) may come from another time zone."""
    at: float | None = time_of({"ts": ts})
    was: float | None = time_of({"ts": than})
    return ts > than if at is None or was is None else at > was


# ---- a new line, and the session that writes it -------------------------------------


def next_id(state: Iterable[str], prefix: str) -> str:
    """The number after the highest one that an id in `state` has with `prefix`."""
    if isinstance(state, core.book.Book):
        return f"{prefix}-{state.top_number(prefix) + 1}"
    nums: list[int] = [
        int(m.group(2))
        for eid in state
        if (m := ledger.constants.ID_RE.match(eid)) is not None and m.group(1) == prefix
    ]
    return f"{prefix}-{max(nums, default=0) + 1}"


def make_event(who: str, ev: str, eid: str, fields: dict[str, object]) -> Event:
    """A line of now, stamped with the kit, the session and the harness."""
    ts: str = datetime.now().astimezone().isoformat(timespec="seconds")
    out: Event = {
        "ts": ts, "who": who, "ev": ev, "id": eid, "f": fields, "kit": kit_version()
    }
    sid: str = session_id()
    if sid:
        out["sid"] = sid
    out["harness"] = harness.event_harness()
    return out


def session_id() -> str:
    """The calling session's id: the first non-blank variable of SID_CHAIN, else ''
    (the one lookup of the core, I6)."""
    for var in constants.SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def vibe_session() -> str:
    """The id of the Vibe session this process runs under (0.3.5 W3, K1): from this
    process's parent upward, at most VIBE_WALK_MAX pids, the first one with a file of
    hook/vibe.py (`_vibe_sid`). '' when the parents cannot be had, or no pid has a
    usable file: never an id of another tool."""
    folder: Path | None = cache_folder()
    if folder is None:
        return ""
    parent: dict[int, int] | None = _parents()
    if parent is None:
        return ""
    pid: int = os.getppid()
    for _ in range(VIBE_WALK_MAX):
        if sid := _vibe_sid(folder / "vibe" / f"{pid}.json"):
            return sid
        if pid not in parent:
            break
        pid = parent[pid]
    return ""


def _parents() -> dict[int, int] | None:
    """The parent pid of every process, from Windows itself or by one
    `ps -A -o pid=,ppid=` call (2 s limit); None when that fails."""
    if ledger.constants.WINDOWS:
        return windows.parents() or None
    try:
        text: str = subprocess.check_output(
            ["ps", "-A", "-o", "pid=,ppid="], stderr=subprocess.DEVNULL, timeout=2,
            text=True, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):  # no ps
        return None
    rows: list[list[str]] = [line.split() for line in text.splitlines()]
    return {
        int(cols[0]): int(cols[1]) for cols in rows
        if len(cols) == 2 and all(c.isascii() and c.isdigit() for c in cols)
    }


def _vibe_sid(path: Path) -> str:
    """The `session` string in a file of hook/vibe.py; '' without a usable one."""
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no file, or one that is not JSON
        return ""
    sid: object = data.get("session") if isinstance(data, dict) else None
    return sid.strip() if isinstance(sid, str) else ""


def sid_token(sid: str) -> str:
    """The short token of session id `sid` (D-497; hook/base.py has a copy, D-288): an
    opencode id (`ses_` and 8 or more letters or digits) gives its last 8 characters,
    its random tail (its head, `ses_` and 4 slow-changing ones, is the same for every
    session of a day); any other id its first 8 (Claude Code, Codex: unchanged)."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def claimed_stage(state: State, sess: str) -> Entry | None:
    """The stage session `sess` claims (none for '')."""
    stages: State = core.book.some(state, core.book.STAGES)  # only those hold a claim
    return next((x for x in stages.values() if sess and x.claim == sess), None)


def no_sid(run_from: str = "") -> str:
    """Why a claim has no session id. In a Vibe shell (VIBE_SESSION set, and rk found
    no session through its parent processes) the cause is the plugin's hooks, which
    wrote no session file; elsewhere the variables are unset, `run_from` says where."""
    if os.environ.get("VIBE_SESSION"):
        return (
            "rk found no Vibe session, so the research-kit plugin's hooks have not "
            "run in it: link the plugin (rk guide setup) and start a new session"
        )
    return f"no session id ({ledger.constants.SID_NAMES} unset){run_from}"


def claim_event(who: str, state: State, stage: str, said: list[str]) -> list[Event]:
    """The claim line of open stage `stage` for the calling session (R3), its
    receipt line in `said`; without a session id [] and a `note: ` line (`say`
    prints it on stderr)."""
    sess: str = session_id()
    if not sess:
        said.append(
            f"note: {stage} not claimed: {no_sid()}; a "
            f"session takes it with rk stage-claim {stage} (parallel plain shells: "
            "export RK_SESSION_ID=<a name of your own> in each first)"
        )
        return []
    old: str = state[stage].claim if stage in state else ""  # add stage --open
    line: str = f"claimed {stage} for session {sid_token(sess)}"
    if old and old != sess:
        line += f" (taken over from {sid_token(old)})"
    held: Entry | None = claimed_stage(state, sess)
    if held is not None and held.id != stage:
        line += f"; {held.id} is no longer claimed by this session"
    said.append(line)
    return [make_event(who, "claim", stage, {"session": sess})]


# ---- finding an entry by what the user calls it -------------------------------------


def _is_called(e: Entry, ref: str) -> bool:
    """Whether `ref` names `e` other than by id: its label, or for a stage its exact
    title or its code (the title up to the first '-', `03b` of `03b-paper-x`). A
    planned title (<kind>-<topic>) has no code; an imported one keeps its own."""
    if e.extra.get("legacy_id") == ref:
        return True
    if e.type != "stage":
        return False
    if ref == e.title:
        return True
    return ref == e.title.split("-", 1)[0] and (
        is_imported(e) or bool(ledger.constants.STAGE_RE.match(e.title))
    )


def matches(state: State, ref: str) -> list[Entry]:
    """The entries that `ref` names other than by id (`_is_called`)."""
    name, code = core.book.text(ref), core.book.text(f"{ref}-")
    near: State = core.book.some(
        state,
        f"label = {name} OR (type = 'stage' AND "
        f"(title = {name} OR substr(title, 1, {len(ref) + 1}) = {code}))",
    )
    return [x for x in near.values() if _is_called(x, ref)]


def ambiguous(ref: str, hits: list[Entry]) -> LedgerError:
    """The refusal of a name that several entries have."""
    cands: str = "; ".join(f"{x.id} {x.title}" for x in hits)
    return LedgerError(f"'{ref}' names more than one entry ({cands}); pass the id")


def _not_there(state: State, ref: str, stage: bool) -> LedgerError:
    """The refusal of a name that no entry has. For a number that only one computer had
    given, it says which one the entry has now."""
    if stage:
        return LedgerError(f"no stage '{ref}'")
    now: str = " or ".join(x.id for x in state.values() if ref in numbers_before(x))
    return LedgerError(f"no such entry {ref}" + (f": it is {now} now" if now else ""))


def _by_uid(state: State, ref: str) -> Entry | None:
    """The entry with the lasting id `ref`. None also when `state` was folded from the
    lines: its entries do not hold their ids."""
    book: State = state.below if isinstance(state, core.book.Layer) else state
    if not isinstance(book, core.book.Book) or not UID_RE.match(ref):
        return None
    return state.get(book.id_of(ref))


def resolve(state: State, ref: str, stage: bool = False) -> str:
    """The real id for `ref`: an id (always wins), else the lasting id of an entry, else
    the single entry `ref` names by label, stage title or stage code. `stage`: it must
    be a stage, and only stages count as matches when one does."""
    e: Entry | None = state.get(ref) or _by_uid(state, ref)
    if e is None:
        hits: list[Entry] = matches(state, ref)
        if stage:
            hits = [x for x in hits if x.type == "stage"] or hits
        if len(hits) > 1:
            raise ambiguous(ref, hits)
        if not hits:
            raise _not_there(state, ref, stage)
        e = hits[0]
    if stage and e.type != "stage":
        name: str = ref if ref == e.id else f"{ref} ({e.id})"
        raise LedgerError(f"{name} is of type {e.type}, not a stage")
    return e.id


def valid_name(value: str, flag: str) -> str:
    """`value` when it is a name without spaces; else refuses the option `flag`."""
    if not ledger.constants.NAME_RE.match(value):
        raise LedgerError(f"{flag} '{value}': letters, digits, _ . - only")
    return value


def valid_title(value: str) -> str:
    """`value` without space around it; refuses one that is empty, too long or has
    several lines."""
    title: str = value.strip()
    if not title or "\n" in title or "\r" in title:
        raise LedgerError("the title is one non-empty line")
    if len(title) > ledger.constants.TITLE_MAX:
        raise LedgerError(
            f"the title has {len(title)} characters (at most "
            f"{ledger.constants.TITLE_MAX}); "
            "put detail in --note"
        )
    return title


# ---- the number and the folder of a stage -------------------------------------------


def _nn(title: str) -> str:
    """The digits a stage title NN[letter]-<kind>-<topic> begins with."""
    return title.split("-", 1)[0].rstrip(string.ascii_lowercase)


def _max_nn(state: State) -> int:
    """The highest NN of a stage title NN[letter]-<kind>-<topic>, imported stages
    too (else the next NN can hit a legacy folder); 0 if none."""
    return max(
        (
            int(_nn(x.title))
            for x in core.book.some(state, "type = 'stage'").values()
            if x.type == "stage" and ledger.constants.STAGE_RE.match(x.title)
        ),
        default=0,
    )


def free_codes(state: State, follows: Entry | None) -> Iterator[str]:
    """The codes a new stage can get, the first one first: the numbers after `_max_nn`,
    or for a stage that `follows` one with an NN, that NN with the letters b to z. A
    code that already names an entry (a label, an imported stage) is left out."""
    codes: Iterator[str] = (f"{n:02d}" for n in itertools.count(_max_nn(state) + 1))
    if follows is not None:
        nn: str = _nn(follows.title)
        codes = iter([nn + c for c in string.ascii_lowercase[1:]])
    return (c for c in codes if not matches(state, c))


def stage_dir(e: Entry) -> str:
    """The folder of stage `e`: pm/stages/P-<n>-<kind>-<topic>/ (n of S-n) for a
    planned title (not imported), else pm/stages/<title>/. The folder keeps the number
    the stage was planned with when it gets another one."""
    if not is_imported(e) and ledger.constants.PLAN_RE.match(e.title):
        first: str = (numbers_before(e) or [e.id])[0]
        return f"pm/stages/P-{num(first)}-{e.title}/"
    return f"pm/stages/{e.title}/"


# ---- small words about an entry -----------------------------------------------------


def num(eid: str) -> int:
    """The number in an id."""
    return int(eid.rsplit("-", 1)[1])


def is_open(e: Entry) -> bool:
    """Stored: what checks decide on (drop, stage-close, start, records)."""
    return e.status in ledger.constants.OPEN_STATUSES


def is_imported(e: Entry) -> bool:
    """Whether `e` is history that was written elsewhere (rk import)."""
    return e.extra.get("imported") is True


def stage_word(e: Entry) -> str:
    """The stage of `e` as a receipt names it."""
    return f"stage {e.stage}" if e.stage else "no stage"


def cut_note(note: str) -> str:
    """The first line of a note that is not empty, at most 60 characters of it."""
    return note.splitlines()[0][:60]


def union(old: list[str], new: list[str]) -> list[str]:
    """`old` and then what only `new` has, each once."""
    return list(dict.fromkeys([*old, *new]))


# ---- writing a file -----------------------------------------------------------------


def replace_file(src: Path, dst: Path) -> None:
    """os.replace. On Windows it fails while another process has `dst` open (an
    editor, an indexer, a virus scanner): retried for about two seconds."""
    for _ in range(WIN_REPLACE_TRIES if ledger.constants.WINDOWS else 0):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(ledger.constants.WIN_POLL_S)
    os.replace(src, dst)


def write_utf8(path: Path, text: str) -> None:
    """`text` as UTF-8 with \\n line ends on every OS. Path.write_text would use
    the Windows code page and \\r\\n there (its newline= needs Python 3.10)."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
