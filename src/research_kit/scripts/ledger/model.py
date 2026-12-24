"""What an entry is, its events folded, how an id is found.

A part of the ledger store: __init__.py lists all of them.
"""

from __future__ import annotations

import difflib
import functools
import hashlib
import json
import os
import re
import string
import subprocess
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path, PurePath
from typing import Any

LEDGER_REL: str = "pm/ledger.jsonl"
WINDOWS: bool = sys.platform == "win32"  # tests set it to run the Windows paths
WIN_POLL_S: float = 0.05  # wait between tries: for the lock, a replace on Windows
WIN_REPLACE_TRIES: int = 40  # about 2 s for an editor or scanner to let go
STATUSES: tuple[str, ...] = (
    "open", "running", "staged", "done", "dropped", "superseded", "planned",
    "shelved",
)
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")  # not done
# the `ev` values fold knows
EVENTS: tuple[str, ...] = ("add", "set", "claim", "renumber")
BUILTIN_TYPES: dict[str, str] = {
    "task": "T",
    "decision": "D",
    "deferred": "DF",
    "fetch": "F",
    "debt": "DB",
    "handoff": "H",
    "stage": "S",
    "event": "E",  # D-641; `known_types`: a project's own declaration wins
}
ID_RE: re.Pattern[str] = re.compile(r"^([A-Z]{1,3})-([1-9][0-9]*)$")
TYPE_DECL_RE: re.Pattern[str] = re.compile(
    r"^<!-- rk:type ([a-z][a-z0-9-]*) ([A-Z]{1,3}) -->$"
)
NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z0-9_.-]+\Z")
STAGE_RE: re.Pattern[str] = re.compile(
    r"^[0-9]{2,}[a-z]?-[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$"
)
PLAN_RE: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9]*-[A-Za-z0-9_.-]+$")
CHECK_FIELDS: tuple[str, ...] = ("result_check", "check_by", "check_key", "unchecked")
SENTENCE_RE: re.Pattern[str] = re.compile(r"(.*?)\s*\(([^()]*)\)(\.?)")
HINT: str = (
    "fix the line by hand outside Claude (agents' edits of the ledger are blocked)"
)
HINT_AGENT: str = (  # off Claude Code (DB-251, D-489): `_hint`
    "fix the line by hand, outside the agent (agents' edits of the ledger are blocked)"
)
NEWER: str = "a newer research-kit may have written it: update the plugin"  # D-217
STR_FIELDS: tuple[str, ...] = (
    "type", "title", "status", "owner", "stage", "note", "desc", "branch"
)
LIST_FIELDS: tuple[str, ...] = ("links", "refs", "commits")
FILE_STATUSES: tuple[str, ...] = ("A", "M", "D", "R")
FILE_KEYS: tuple[str, ...] = ("path", "old", "status", "add", "del", "commit")
TITLE_MAX: int = 160
SCRIPT: Path = Path(__file__).resolve()
KIT_VERSION: Path = SCRIPT.parents[2] / "VERSION"
SID_ENV: str = "CLAUDE_CODE_SESSION_ID"
RK_SID_ENV: str = "RK_SESSION_ID"  # set by the hooks; read first (arch1-r6 I6)
# the session id lookup order; hook/base.py has its own copy (D-288), a test compares
SID_CHAIN: tuple[str, ...] = (
    RK_SID_ENV, "OPENCODE_SESSION_ID", "CODEX_THREAD_ID", SID_ENV
)
VIBE_WALK_MAX: int = 20  # parent pids `vibe_session` looks at
SID_NAMES: str = (  # messages
    "RK_SESSION_ID, OPENCODE_SESSION_ID, CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID"
)


class LedgerError(Exception):
    """User-facing error; str(e) is the whole message."""


class DuplicateId(LedgerError):
    """Two entries with one number: two computers logged it before a sync (D-642)."""


@dataclass
class Entry:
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


State = dict[str, Entry]  # the ledger folded: every entry by its id


# ---- reading and folding ----------------------------------------------------


def _hint() -> str:
    """The hand-fix hint of a bad ledger line: HINT (it names Claude) under Claude
    Code only, else HINT_AGENT (DB-251; D-489: none too)."""
    return HINT if _detected() == "claude-code" else HINT_AGENT


def _bad(n: int, what: str, hint: str | None = None) -> LedgerError:
    return LedgerError(f"{LEDGER_REL}:{n}: {what}; {hint or _hint()}")


def _worktree_main(gitdir: PurePath) -> PurePath | None:
    """<main> when `gitdir` is <main>/.git/worktrees/<name>; else None, also for a
    path below <name> (a submodule in a worktree)."""
    trees: PurePath = gitdir.parent
    if trees.name != "worktrees" or trees.parent.name != ".git":
        return None
    return trees.parent.parent


def _main_checkout(d: Path) -> Path:
    """The main checkout when `d` is a git worktree whose main checkout holds the
    ledger (`.git` file -> <main>/.git/worktrees/<name>, nothing below it); else
    `d`, e.g. for a submodule, also one inside a worktree. Never runs git."""
    git: Path | None = _git_file(d)
    main: PurePath | None = _worktree_main(git) if git else None
    return Path(main) if main and (Path(main) / LEDGER_REL).is_file() else d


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


def _git_folder(repo: Path) -> Path | None:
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
    for d in [start] if explicit else [start, *start.parents]:
        if (d / LEDGER_REL).is_file():
            return d if explicit else _main_checkout(d)
    for d in [] if explicit else [start, *start.parents]:
        if os.path.lexists(d / ".git"):  # the nearest git root: a worktree?
            main: Path = _main_checkout(d)
            if main != d:
                return main
            break
    where: str = "" if explicit else " or above"
    raise LedgerError(
        f"no {LEDGER_REL} in {start}{where}; run rk init or pass --repo"
    )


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
    return next(
        (f"{where} declares {x.rstrip()}" for where, x in lines
         if x.startswith("<!-- rk:type event ")), "",
    )


def known_types(repo: Path) -> dict[str, str]:
    """Builtin types plus `<!-- rk:type <name> <PREFIX> -->` lines in pm/kinds/. A
    project may use the name `event` and the prefix E for itself, as before rk had
    them: rk's event then gives way, or takes the prefix EV."""
    types: dict[str, str] = {k: v for k, v in BUILTIN_TYPES.items() if k != "event"}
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
        free: list[str] = [BUILTIN_TYPES["event"], "EV"]
        free += [f"EV{c}" for c in string.ascii_uppercase]
        types["event"] = next(p for p in free if p not in types.values())
    return types


def check_type(name: str, types: dict[str, str]) -> str:
    if name in types:
        return name
    close: list[str] = difflib.get_close_matches(name, list(types), n=1)
    hint: str = f"; did you mean '{close[0]}'?" if close else ""
    raise LedgerError(f"unknown type '{name}'; known: {', '.join(types)}{hint}")


def _a(typ: str) -> str:
    """A type with its article, for messages."""
    return f"{'an' if typ[0] in 'aeiou' else 'a'} {typ}"


def _rows(raw: bytes) -> list[tuple[int, dict[str, object]]]:
    """(line number, line) of each line, as they stand in the file. The same line a
    second time does not count: git can write one twice (a merge pull, then a rebase
    pull with lines not committed, D-654). Accepted loss: a change that an older kit
    wrote twice within one second, with another one between, counts once (`_date`
    sees to it that this kit writes no such line)."""
    out: list[tuple[int, dict[str, object]]] = []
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
            raise _bad(n, "not a JSON line") from None
        if not isinstance(obj, dict):
            raise _bad(n, "not a JSON object")
        out.append((n, obj))
    return out


# A half character: what json reads from a cut emoji, and Python from a byte on the
# command line that is not UTF-8. No file and no terminal takes it.
HALF_RE: re.Pattern[str] = re.compile("[\ud800-\udfff]")
HALF_LINE_RE: re.Pattern[bytes] = re.compile(rb"\\u[dD][89a-fA-F]")  # or an emoji


def _has_half(val: object) -> bool:
    return HALF_RE.search(json.dumps(val, ensure_ascii=False)) is not None


def _refuse_half(ev: dict[str, object]) -> None:
    """Refuses a new line `ev` with a half character in one of its texts."""
    f: object = ev["f"]
    assert isinstance(f, dict)
    for key, val in f.items():
        if _has_half(val):
            raise LedgerError(
                f"the {key} of {ev['id']} holds a character that is not valid UTF-8 "
                "(a cut emoji, or a byte of another encoding): nothing was written; "
                "type that text again and repeat the command"
            )


def _readable(
    raw: bytes, events: list[tuple[int, dict[str, object]]]
) -> list[tuple[int, dict[str, object]]]:
    """`events` of the ledger `raw` with a ? for each half character, which an older
    kit took. Only after `_renumbered`: a line_key is made of the text as written."""
    if not HALF_LINE_RE.search(raw):
        return events
    lines: list[bytes] = raw.split(b"\n")
    out: list[tuple[int, dict[str, object]]] = []
    for n, ev in events:
        if HALF_LINE_RE.search(lines[n - 1]) and _has_half(ev):
            ev = json.loads(HALF_RE.sub("?", json.dumps(ev, ensure_ascii=False)))
        out.append((n, ev))
    return out


def line_key(ev: dict[str, object]) -> str:
    """A ledger line's name, from its content: the same on every computer. Without
    `on`: the adds of one write may name each other."""
    plain: dict[str, object] = {k: v for k, v in ev.items() if k != "on"}
    text: str = json.dumps(plain, sort_keys=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:16]


def _time(ev: dict[str, object]) -> float | None:
    """The time of a line in seconds; None when it cannot be read or has no zone."""
    try:
        at: datetime = datetime.fromisoformat(str(ev.get("ts")))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


def _when(ev: dict[str, object]) -> tuple[float, str]:
    """Sort key: the earlier line first, in the same order on every computer."""
    return _time(ev) or 0.0, line_key(ev)


def _ids_of(then: object) -> list[str]:
    """The ids of a decision's `then`; [] for "later: ...", "nothing: ..." or none."""
    ids: list[str] = str(then).split(", ")
    return ids if all(ID_RE.match(i) for i in ids) else []


def _records(sentence: str) -> re.Match[str] | None:
    """SENTENCE_RE on one line of a stage's `result` that ends with its records, "...
    released (T-5, D-3)": group 2 holds their ids; None without such a list."""
    m: re.Match[str] | None = SENTENCE_RE.fullmatch(sentence)
    if m and m[1] and all(ID_RE.match(x.strip()) for x in m[2].split(",")):
        return m
    return None


def numbers_before(e: Entry, at: float = 0.0) -> list[str]:
    """The numbers that entry `e` had at the time `at` (in seconds) and has no more: []
    for one that never moved or had moved by then (`_renumbered`)."""
    numbers, _, until = str(e.extra.get("was", "")).partition(" until ")
    return numbers.split(", ") if at < (_time({"ts": until}) or 0.0) else []


def _check_files(val: object, n: int) -> list[dict[str, object]]:
    """The `files` field of an event: a list of {path, old, status, add, del,
    commit} (add and del ints, -1 for a binary file); a bad shape is refused."""
    if not isinstance(val, list):
        raise _bad(n, "field files must be a list of file objects")
    for x in val:
        if not (
            isinstance(x, dict)
            and set(x) == set(FILE_KEYS)
            and all(isinstance(x[k], str) for k in ("path", "old", "commit"))
            and x["status"] in FILE_STATUSES
            and all(isinstance(x[k], int) and not isinstance(x[k], bool)
                    for k in ("add", "del"))
        ):
            raise _bad(
                n, f"field files: each file needs {', '.join(FILE_KEYS)} "
                "(status A, M, D or R; add and del integers)"
            )
    return [dict(x) for x in val]


def _apply(e: Entry, f: dict[str, object], n: int) -> None:
    for key, val in f.items():
        if key in STR_FIELDS:
            if not isinstance(val, str):
                raise _bad(n, f"field {key} must be a string")
            setattr(e, key, val)
        elif key in LIST_FIELDS:
            if not isinstance(val, list) or not all(isinstance(v, str) for v in val):
                raise _bad(n, f"field {key} must be a list of strings")
            setattr(e, key, [str(v) for v in val])
        elif key == "files":
            e.files = _check_files(val, n)
        elif isinstance(val, (str, bool)):
            e.extra[key] = val
            if key == "date" and isinstance(val, str):
                e.created = val
        else:
            raise _bad(n, f"field {key} must be a string or boolean")


def _checks_another(e: Entry, f: dict[str, object]) -> bool:
    """Whether `f` holds verdicts for another draft than the one stage `e` has now: the
    other computer had stored its own meanwhile. Verdicts name their draft by its key
    (`_cmd_stage_result`); those of a line that names none count for no draft."""
    return bool(f.get("result_check")) and (
        f.get("check_key") != e.extra.get("result_key", "")
    )


VERSION_RE: re.Pattern[str] = re.compile(
    r"(\d+(?:\.\d+)*)(?:([+-])([0-9A-Za-z.-]+))?"
)


def _version(v: str) -> tuple[Any, ...]:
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


def _hint_for(kit: object) -> str:
    """The upgrade hint when `kit` (a line's `kit` stamp) is newer than this rk,
    else the plain hand-fix hint (DB-124 m3)."""
    mine: tuple[Any, ...] = _version(kit_version())
    newer: bool = isinstance(kit, str) and bool(mine) and _version(kit) > mine
    return NEWER if newer else _hint()


def _newer_kit(events: list[tuple[int, dict[str, object]]], err: LedgerError) -> None:
    """Raise the clear error when the line `err` names was written by a kit newer
    than this one (its fields may be unknown here); else return."""
    m: re.Match[str] | None = re.match(rf"{re.escape(LEDGER_REL)}:(\d+): ", str(err))
    mine: tuple[Any, ...] = _version(kit_version())
    for n, ev in events:
        kit: object = ev.get("kit")
        if m and n == int(m[1]) and isinstance(kit, str) and mine:
            if _version(kit) > mine:
                raise LedgerError(
                    f"{LEDGER_REL} line {n} was written by kit {kit}, newer than "
                    f"this rk ({kit_version()}): update research-kit, then run "
                    "rk-sync and rk-doctor"
                ) from None


def _by_time(
    events: list[tuple[int, dict[str, object]]],
) -> list[tuple[int, dict[str, object]]]:
    """The lines in the order of their times, so that of two changes the later one
    counts wherever a git pull put it (D-655). As they stand in the file: lines of
    the same time; one whose time cannot be read, after all above it. A line that is
    older than the add of its entry (a clock that is behind) comes after the add."""
    last: float = 0.0
    added: dict[str, float] = {}  # id -> when it was added
    timed: list[tuple[float, tuple[int, dict[str, object]]]] = []
    for n, ev in events:
        own: float | None = _time(ev)
        at: float = last if own is None else own
        last = max(last, at)
        timed.append((at, (n, ev)))
        if ev.get("ev") == "add":
            added.setdefault(str(ev.get("id")), at)
    timed.sort(key=lambda x: max(x[0], added.get(str(x[1][1].get("id")), 0.0)))
    return [x for _, x in timed]


def fold(
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, Entry] | None = None,
) -> dict[str, Entry]:
    """Fold events into a new state, or into `state` in place when given: in the
    order of their times (`_by_time`). A line that fails and was written by a newer
    kit says so (`_newer_kit`)."""
    try:
        return _fold(_by_time(events), state)
    except LedgerError as err:
        _newer_kit(events, err)
        raise


def _fold(
    events: list[tuple[int, dict[str, object]]],
    state: dict[str, Entry] | None,
) -> dict[str, Entry]:
    state = {} if state is None else state
    for n, ev in events:
        ts, who, kind, eid, f = (ev.get(k) for k in ("ts", "who", "ev", "id", "f"))
        if not (
            isinstance(ts, str)
            and isinstance(who, str)
            and isinstance(eid, str)
            and isinstance(f, dict)
        ):
            raise _bad(n, "needs string ts, who, id and an object f")
        if kind not in EVENTS:
            raise _bad(n, f"unknown ev {kind!r}", NEWER)
        if not ID_RE.match(eid):
            raise _bad(n, f"bad id {eid!r}")
        status: object = f.get("status")
        if status is not None and status not in STATUSES:
            raise _bad(n, f"unknown status {status!r}")
        queue: object = f.get("queue")
        if queue is not None:  # a Fraction string, read by _queue
            try:
                Fraction(queue if isinstance(queue, str) else "")
            except (ValueError, ZeroDivisionError):
                raise _bad(
                    n, f"bad queue {queue!r}: want a number like 2 or 3/2"
                ) from None
        if kind == "claim":
            claimed: Entry | None = _claim(state, eid, f, n, ev.get("kit"))
            if claimed is None:  # ignored: the entry's age and lines stay (DB-113)
                continue
            entry = claimed
        elif kind == "add":
            if eid in state:
                raise DuplicateId(
                    f"{LEDGER_REL}: duplicate id {eid}: lines "
                    f"{state[eid].lines[0]} and {n}; {_hint()}"
                )
            if not (
                isinstance(f.get("type"), str)
                and isinstance(f.get("title"), str)
                and status is not None
            ):
                raise _bad(n, "an add needs type, title and status")
            entry: Entry = Entry(
                eid, "", "", "", "", "", "", [], [], ts, ts, {}, []
            )
            state[eid] = entry
        else:
            found: Entry | None = state.get(eid)
            if found is None and kind == "renumber":  # its add stands further down
                continue
            if found is None:
                raise _bad(n, f"set on unknown id {eid}")
            entry = found
        if _checks_another(entry, f):
            f = {k: v for k, v in f.items() if k not in CHECK_FIELDS}
        if kind != "claim":
            _apply(entry, f, n)
        if status == "running":
            entry.started = ts
        if entry.status != "open":  # stage-close, drop or shelve end a claim
            entry.claim = entry.unclaimed = ""
        at: float | None = _time(ev)
        was: float | None = _time({"ts": entry.updated})
        # by the instant, not the text: a line older than the add (`_by_time`) may
        # come from another time zone
        if (ts > entry.updated) if at is None or was is None else at > was:
            entry.updated = ts
        entry.lines.append(n)
    return state


def _claim(
    state: dict[str, Entry], eid: str, f: dict[str, object], n: int, kit: object = None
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
        raise _bad(
            n, 'a claim needs f {"session": <session id>} only', _hint_for(kit)
        )
    e: Entry | None = state.get(eid)
    if e is None or e.type != "stage":
        raise _bad(n, f"claim on {eid}: not a stage")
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


def next_id(state: Iterable[str], prefix: str) -> str:
    nums: list[int] = [
        int(m.group(2))
        for eid in state
        if (m := ID_RE.match(eid)) is not None and m.group(1) == prefix
    ]
    return f"{prefix}-{max(nums, default=0) + 1}"


@functools.cache
def kit_version() -> str:
    """The kit version from the core's VERSION file; 'unknown' if unreadable."""
    try:
        v: str = KIT_VERSION.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return "unknown"
    return v or "unknown"


def make_event(
    who: str, ev: str, eid: str, fields: dict[str, object]
) -> dict[str, object]:
    ts: str = datetime.now().astimezone().isoformat(timespec="seconds")
    out: dict[str, object] = {
        "ts": ts, "who": who, "ev": ev, "id": eid, "f": fields, "kit": kit_version()
    }
    sid: str = session_id()
    if sid:
        out["sid"] = sid
    out["harness"] = event_harness()
    return out


def event_harness() -> str:
    """The harness a new event is written under (D-535): caps.detect; '' when it
    detects none."""
    from research_kit.scripts import caps

    harness: str = caps.detect()
    return "" if harness == caps.FALLBACK else harness


def session_id() -> str:
    """The calling session's id: the first non-blank variable of SID_CHAIN, else ''
    (the one lookup of the core, I6)."""
    for var in SID_CHAIN:
        sid: str = os.environ.get(var, "").strip()
        if sid:
            return sid
    return ""


def cache_folder() -> Path | None:
    """rk's folder in the user's cache: under $XDG_CACHE_HOME when that is absolute,
    else ~/.cache; None without a home."""
    xdg: str = os.environ.get("XDG_CACHE_HOME", "")
    try:
        base: Path = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".cache"
    except RuntimeError:
        return None
    return base / "research-kit"


def vibe_session() -> str:
    """The id of the Vibe session this process runs under (0.3.5 W3, K1): one
    `ps -A -o pid=,ppid=` call (2 s limit), then from this process's parent upward, at
    most VIBE_WALK_MAX pids, the first one with a non-empty `session` string in
    vibe/<pid>.json of `cache_folder` (hook/vibe.py writes the file). '' when
    `ps` is missing, fails or is slow, or no pid has a usable file: never an id of
    another tool."""
    folder: Path | None = cache_folder()
    if folder is None:
        return ""
    try:
        text: str = subprocess.check_output(
            ["ps", "-A", "-o", "pid=,ppid="], stderr=subprocess.DEVNULL, timeout=2,
            text=True, errors="replace",
        )
    except (OSError, subprocess.SubprocessError):  # no ps
        return ""
    parent: dict[str, str] = {}
    for line in text.splitlines():
        cols: list[str] = line.split()
        if len(cols) == 2 and all(c.isascii() and c.isdigit() for c in cols):
            parent[cols[0]] = cols[1]
    pid: str = str(os.getppid())
    for _ in range(VIBE_WALK_MAX):
        try:
            data: object = json.loads(
                (folder / "vibe" / f"{pid}.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError):  # no file, or one that is not JSON: go on up
            data = None
        sid: object = data.get("session") if isinstance(data, dict) else None
        if isinstance(sid, str) and sid.strip():
            return sid.strip()
        pid = parent.get(pid, "")
        if not pid:
            break
    return ""


def sid_token(sid: str) -> str:
    """The short token of session id `sid` (D-497; hook/base.py has a copy, D-288): an
    opencode id (`ses_` and 8 or more letters or digits) gives its last 8 characters,
    its random tail (its head, `ses_` and 4 slow-changing ones, is the same for every
    session of a day); any other id its first 8 (Claude Code, Codex: unchanged)."""
    return sid[-8:] if re.fullmatch(r"ses_[0-9A-Za-z]{8,}", sid) else sid[:8]


def _claimed(state: dict[str, Entry], sess: str) -> Entry | None:
    """The stage session `sess` claims (none for '')."""
    return next((x for x in state.values() if sess and x.claim == sess), None)


def _no_sid(run_from: str = "") -> str:
    """Why a claim has no session id. In a Vibe shell (VIBE_SESSION set, and rk found
    no session through its parent processes) the cause is the plugin's hooks, which
    wrote no session file; elsewhere the variables are unset, `run_from` says where."""
    if os.environ.get("VIBE_SESSION"):
        return (
            "rk found no Vibe session, so the research-kit plugin's hooks have not "
            "run in it: link the plugin (rk guide setup) and start a new session"
        )
    return f"no session id ({SID_NAMES} unset){run_from}"


def _claim_event(
    who: str, state: dict[str, Entry], stage: str, said: list[str]
) -> list[dict[str, object]]:
    """The claim line of open stage `stage` for the calling session (R3), its
    receipt line in `said`; without a session id [] and a `note: ` line (`_say`
    prints it on stderr)."""
    sess: str = session_id()
    if not sess:
        said.append(
            f"note: {stage} not claimed: {_no_sid()}; a "
            f"session takes it with rk stage-claim {stage} (parallel plain shells: "
            "export RK_SESSION_ID=<a name of your own> in each first)"
        )
        return []
    old: str = state[stage].claim if stage in state else ""  # add stage --open
    line: str = f"claimed {stage} for session {sid_token(sess)}"
    if old and old != sess:
        line += f" (taken over from {sid_token(old)})"
    held: Entry | None = _claimed(state, sess)
    if held is not None and held.id != stage:
        line += f"; {held.id} is no longer claimed by this session"
    said.append(line)
    return [make_event(who, "claim", stage, {"session": sess})]


def replace_file(src: Path, dst: Path) -> None:
    """os.replace. On Windows it fails while another process has `dst` open (an
    editor, an indexer, a virus scanner): retried for about two seconds."""
    for _ in range(WIN_REPLACE_TRIES if WINDOWS else 0):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(WIN_POLL_S)
    os.replace(src, dst)


def write_utf8(path: Path, text: str) -> None:
    """`text` as UTF-8 with \\n line ends on every OS. Path.write_text would use
    the Windows code page and \\r\\n there (its newline= needs Python 3.10)."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def _matches(state: dict[str, Entry], ref: str) -> list[Entry]:
    """Entries `ref` names other than by id: its label, or for a stage its exact
    title or its code (the title up to the first '-', `03b` of `03b-paper-x`). A
    planned title (<kind>-<topic>) has no code; an imported one keeps its own."""
    return [
        x
        for x in state.values()
        if x.extra.get("legacy_id") == ref
        or (
            x.type == "stage"
            and (
                ref == x.title
                or (
                    ref == x.title.split("-", 1)[0]
                    and (_imported(x) or bool(STAGE_RE.match(x.title)))
                )
            )
        )
    ]


def _ambiguous(ref: str, hits: list[Entry]) -> LedgerError:
    cands: str = "; ".join(f"{x.id} {x.title}" for x in hits)
    return LedgerError(f"'{ref}' names more than one entry ({cands}); pass the id")


def resolve(state: dict[str, Entry], ref: str, stage: bool = False) -> str:
    """The real id for `ref`: an id (always wins), else the single entry `ref`
    names by label, stage title or stage code. `stage`: it must be a stage, and
    only stages count as matches when one does."""
    e: Entry | None = state.get(ref)
    if e is None:
        hits: list[Entry] = _matches(state, ref)
        if stage:
            hits = [x for x in hits if x.type == "stage"] or hits
        if len(hits) > 1:
            raise _ambiguous(ref, hits)
        if not hits:
            now: str = " or ".join(  # a number that only one computer had given it
                x.id for x in state.values() if ref in numbers_before(x)
            )
            raise LedgerError(
                f"no stage '{ref}'" if stage
                else f"no such entry {ref}" + (f": it is {now} now" if now else "")
            )
        e = hits[0]
    if stage and e.type != "stage":
        name: str = ref if ref == e.id else f"{ref} ({e.id})"
        raise LedgerError(f"{name} is a {e.type}, not a stage")
    return e.id


def _name(value: str, flag: str) -> str:
    if not NAME_RE.match(value):
        raise LedgerError(f"{flag} '{value}': letters, digits, _ . - only")
    return value


def _title(value: str) -> str:
    title: str = value.strip()
    if not title or "\n" in title or "\r" in title:
        raise LedgerError("the title is one non-empty line")
    if len(title) > TITLE_MAX:
        raise LedgerError(
            f"the title has {len(title)} characters (at most {TITLE_MAX}); "
            "put detail in --note"
        )
    return title


def then_ids(e: Entry) -> list[str]:
    """The entries that carry decision `e` out; [] for "later", "nothing" or none."""
    return _ids_of(e.extra.get("then"))


def _max_nn(state: dict[str, Entry]) -> int:
    """The highest NN of a stage title NN[letter]-<kind>-<topic>, imported stages
    too (else the next NN can hit a legacy folder); 0 if none."""
    return max(
        (
            int(x.title.split("-", 1)[0].rstrip(string.ascii_lowercase))
            for x in state.values()
            if x.type == "stage" and STAGE_RE.match(x.title)
        ),
        default=0,
    )


def _stage_dir(e: Entry) -> str:
    """The folder of stage `e`: pm/stages/P-<n>-<kind>-<topic>/ (n of S-n) for a
    planned title (not imported), else pm/stages/<title>/. The folder keeps the number
    the stage was planned with when it gets another one."""
    if not _imported(e) and PLAN_RE.match(e.title):
        first: str = (numbers_before(e) or [e.id])[0]
        return f"pm/stages/P-{_num(first)}-{e.title}/"
    return f"pm/stages/{e.title}/"


def _num(eid: str) -> int:
    return int(eid.rsplit("-", 1)[1])


def _is_open(e: Entry) -> bool:
    """Stored: what checks decide on (drop, stage-close, start, records)."""
    return e.status in OPEN_STATUSES


def _imported(e: Entry) -> bool:
    return e.extra.get("imported") is True


def _stage_word(e: Entry) -> str:
    return f"stage {e.stage}" if e.stage else "no stage"


def _cut(note: str) -> str:
    return note.splitlines()[0][:60]


def _union(old: list[str], new: list[str]) -> list[str]:
    return list(dict.fromkeys([*old, *new]))


def _detected() -> str:
    """The detected harness (caps.detect); '' when `caps.load` refuses its capability
    file (ValueError). Callers read '' as unknown: the advisory teardown tail, the
    plain `rk sync` hint, no CLAUDE.md made by rk init or rk sync. A caps.py that
    fails to import is an install fault and raises."""
    from research_kit.scripts import caps

    harness: str = caps.detect()
    try:
        caps.load(harness)
    except ValueError:
        return ""
    return harness
