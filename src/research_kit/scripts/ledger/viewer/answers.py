"""What the viewer asks for, as data: the list, an entry, the log, the story, a thread,
a trace, a search, and the user's visits to the status page.

Each function answers one address of server.py; a query it does not take is a
`BadQuery`.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from urllib.parse import parse_qs

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import core, search, show, story, viewer

Data = dict[str, object]  # the answer to a POST, or its body
Answer = tuple[int, Mapping[str, object]]  # HTTP status and data

# ---- what an address asks for -------------------------------------------------------

ENTRY_ID: re.Pattern[str] = re.compile(r"[A-Z]+-[0-9]+")


class BadQuery(ValueError):
    """A query that its address does not take (400); the text says what it wants."""


def parse_query(query: str) -> dict[str, list[str]]:
    """The values of each key; a key without a value has an empty one."""
    return parse_qs(query, keep_blank_values=True)


def one_value(
    q: dict[str, list[str]],
    key: str,
    fits: Callable[[str], object],
    want: str,
    needed: bool = False,
) -> str:
    """The value of `key`, "" when it was not given. BadQuery with `want` when it was
    given twice, does not fit, or is `needed` and missing."""
    values: list[str] = q.get(key, [])
    if len(values) > 1 or (needed and not values) or not all(map(fits, values)):
        raise BadQuery(want)
    return values[0] if values else ""


def _is_day(text: str) -> bool:
    """Whether `text` is a day of the calendar, written YYYY-MM-DD."""
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return False
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None


def _moment(text: object) -> datetime.datetime | None:
    """The time an ISO text with its zone names; None for anything else, also for one
    that this computer's calendar cannot hold."""
    try:
        t: datetime.datetime | None = (
            datetime.datetime.fromisoformat(text) if isinstance(text, str) else None
        )
        return t.astimezone() if t is not None and t.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


# ---- the ledger ---------------------------------------------------------------------


def _read(repo: Path) -> tuple[list[core.model.Line], core.model.State]:
    """Events and folded state."""
    events: list[core.model.Line] = core.store.read_events(repo)
    return events, core.model.fold(events)


def payload(repo: Path) -> dict[str, object]:
    """The whole ledger as JSON-ready data: entries, raw events, known types, and
    the plan (planned stage ids in queue order, `~NN` forecast), both from the kit."""
    try:
        events, state = _read(repo)
    except core.model.LedgerError:
        # ponytail: a reader can catch a half-written last line; one retry, no
        # shared lock with writers. Add a lock if retries show up as 500s.
        time.sleep(0.05)
        events, state = _read(repo)
    return {
        "repo": str(repo),  # first key on purpose: the port probe reads a prefix
        # shown: the status to display (D-56); the shape is the core's (DB-119)
        "entries": [show.views.entry_json(state, e) for e in state.values()],
        "events": [
            {
                "line": n,
                **{k: ev.get(k) for k in ("ts", "who", "ev", "id", "f")},
                **viewer.entries.meta(ev),
            }
            for n, ev in events
        ],
        "types": core.model.known_types(repo),
        "plan": viewer.entries.plan(state),
    }


def _stamp(paths: list[Path]) -> str:
    """inode, size and mtime of each file, "-" for a missing one: changes when
    any of them is written, replaced, added or removed."""
    parts: list[str] = []
    for p in paths:
        try:
            st: os.stat_result = p.stat()
            parts.append(f"{st.st_ino}.{st.st_size}.{st.st_mtime_ns}")
        except OSError:
            parts.append("-")
    return " ".join(parts)


def head(repo: Path) -> dict[str, str]:
    """/api/head (B1): a few stat calls the open viewer polls, so it fetches
    /api/entries or /api/notes again only when what they read has changed."""
    kinds: Path = repo / "pm" / "kinds"
    lp: list[Path] = [repo / ledger.constants.LEDGER_REL]
    lp += sorted(kinds.glob("*.md")) if kinds.is_dir() else []
    return {
        "ledger": _stamp(lp),
        "notes": _stamp([repo / constants.NOTES_REL, repo / constants.INBOX_REL]),
    }


# ---- the list, an entry, the log ----------------------------------------------------


def list_data(repo: Path, query: str) -> Answer:
    """/api/entries: every entry with the few fields that a list needs
    (viewer.entries.listed)."""
    return 200, viewer.entries.indexed(
        repo, lambda con: viewer.entries.listed(con, repo)
    )


def entry_data(repo: Path, query: str) -> Answer:
    """/api/entry: `?id=<ID>`, all of one entry and its lines."""
    eid: str = one_value(
        parse_query(query), "id", ENTRY_ID.fullmatch, "expected one entry id",
        needed=True,
    )
    data: Mapping[str, object] | None = viewer.entries.indexed(
        repo, lambda con: viewer.entries.full(con, repo, eid)
    )
    return (200, data) if data else (404, {"error": f"no such entry {eid}"})


def log_data(repo: Path, query: str) -> Answer:
    """/api/log: `?ids=<ID>,<ID>` (without it the lines of all entries),
    `?skip=<lines>`, `?limit=<1..1000>` (200), `?order=oldest` or `newest` (the
    default)."""
    q: dict[str, list[str]] = parse_query(query)
    # ponytail: http.server takes an address of 64 KB, about 8,000 ids; a page that
    # shows more of a ledger asks for all lines and leaves out the others itself
    ids: str = one_value(
        q, "ids", re.compile(r"[A-Z]+-[0-9]+(,[A-Z]+-[0-9]+)*").fullmatch,
        "expected ids with commas between them",
    )
    skip: str = one_value(
        q, "skip", re.compile(r"[0-9]{1,9}").fullmatch, "expected skip, a number"
    )
    limit: str = one_value(
        q, "limit", re.compile(r"[1-9][0-9]{0,2}|1000").fullmatch,
        "expected limit 1 to 1000",
    )
    order: str = one_value(
        q, "order", ("newest", "oldest").__contains__, "expected order newest or oldest"
    )
    piece: viewer.entries.Piece = viewer.entries.Piece(
        ids=frozenset(ids.split(",") if ids else ()), skip=int(skip or 0),
        limit=int(limit or 200), oldest=order == "oldest",
    )
    return 200, viewer.entries.indexed(
        repo, lambda con: viewer.entries.log(con, repo, piece)
    )


def match_data(repo: Path, query: str) -> Answer:
    """/api/match: the ids of the entries that hold all that is given: `?text=`,
    `?file=` (with `whole=1` that very path) and `?commit=`, at least one of them."""
    q: dict[str, list[str]] = parse_query(query)
    text, file, commit = (
        one_value(
            q, key, lambda x: x.strip() and len(x) <= 500, f"expected one {key}"
        )
        for key in ("text", "file", "commit")
    )
    if not (text or file or commit):
        raise BadQuery("expected text, file or commit")
    whole: str = one_value(q, "whole", "1".__eq__, "expected whole=1")
    want: viewer.entries.Wanted = viewer.entries.Wanted(
        text=text, file=file, whole=bool(whole), commit=commit
    )
    return 200, {"ids": viewer.entries.indexed(
        repo, lambda con: viewer.entries.matching(con, want)
    )}


# ---- story, thread, trace, find -----------------------------------------------------

# searches by meaning in turn: ten at once took 6 s, ten in a row take 1 s
FIND_LOCK: threading.Lock = threading.Lock()


def story_data(repo: Path, query: str) -> Answer:
    """/api/story: `?stage=S-n` (one stage), `?since=YYYY-MM-DD` and
    `?visit=<ISO time or nothing>` (the visit an open page was loaded with, in place of
    the stored one), each at most once. Reads the derived index (search.index.index_dir:
    pm/.index, made on first use). story/data.py and search/index.py load on first use,
    so a viewer without them still serves everything else."""
    q: dict[str, list[str]] = parse_query(query)
    stage: str = one_value(q, "stage", ENTRY_ID.fullmatch, "expected one stage id")
    since: str = one_value(q, "since", _is_day, "expected since=YYYY-MM-DD")
    visit: str = one_value(
        q, "visit", lambda v: not v or _moment(v),
        "expected visit=<ISO time with its zone>",
    )
    if "visit" not in q:
        visit = story.overview.last_visit(repo, viewer.running.STATE_DIR)
    had: frozenset[str] | None = story.overview.lines_then(
        repo, viewer.running.STATE_DIR, visit
    )
    data: story.shapes.Story = viewer.entries.indexed(
        repo, lambda con: story.data.build(
            con, stage, since, repo=repo, visit=visit, had=had
        )
    )
    if stage and not data["stages"]:
        return 404, {"error": f"no such stage {stage}"}
    return 200, data


def thread_data(repo: Path, query: str) -> Answer:
    """/api/thread: `?stage=S-n`, or `?stage=` for what stands outside a stage: its
    decisions, their work and the proof (story.thread.thread; may run git)."""
    sid: str = one_value(
        parse_query(query), "stage", lambda s: not s or ENTRY_ID.fullmatch(s),
        "expected one stage id, or stage= for outside a stage", needed=True,
    )

    def ask(con: sqlite3.Connection) -> Answer:
        """The thread; 404 for an id that is no stage."""
        if sid and not viewer.entries.is_stage(con, sid):
            return 404, {"error": f"no such stage {sid}"}
        return 200, story.thread.thread(con, repo, sid)

    return viewer.entries.indexed(repo, ask)


def trace_query(query: str) -> tuple[str, int, str]:
    """Root, depth and side of a trace: `?root=<what rk trace takes>`, `?id=<ID>` or
    `?path=<PATH>` (exactly one), optional `depth` (1 to 6, default 2) and `side` (up,
    down, both). BadQuery says what else was expected."""
    q: dict[str, list[str]] = parse_query(query)
    roots: list[str] = [x for key in ("id", "path", "root") for x in q.get(key, [])]
    if len(roots) != 1:
        raise BadQuery("expected one of root, id or path")
    root: str = roots[0]
    if "id" in q and not re.fullmatch(r"[A-Z]{1,3}-[1-9][0-9]*", root):
        raise BadQuery("expected one entry id")
    if not root.strip() or len(root) > 500 or "\x00" in root:
        raise BadQuery("expected one path")
    depth: str = one_value(
        q, "depth", re.compile(r"[1-6]").fullmatch, "expected depth 1 to 6"
    )
    side: str = one_value(
        q, "side", ("up", "down", "both").__contains__, "expected side up, down or both"
    )
    return root, int(depth or 2), side or "both"


def trace_data(repo: Path, query: str) -> Answer:
    """/api/trace (trace_query): the lineage of story.trace.trace."""
    root, depth, side = trace_query(query)
    try:
        return 200, viewer.entries.indexed(
            repo, lambda con: story.trace.trace(con, root, depth, side, repo=repo)
        )
    except KeyError:
        return 404, {"error": f"no such entry {root}"}


def find_data(repo: Path, query: str) -> Answer:
    """/api/find: `?q=<words>&limit=<1..100>` answers with what `rk find --json`
    prints (search/find.py is the one implementation of the lookup)."""
    q: dict[str, list[str]] = parse_query(query)
    text: str = one_value(
        q, "q", lambda x: x.strip() and len(x) <= 200 and "\x00" not in x,
        "expected one q (1 to 200 characters)", needed=True,
    )
    limit: str = one_value(
        q, "limit", lambda x: re.fullmatch(r"[0-9]{1,3}", x) and 1 <= int(x) <= 100,
        "expected limit 1 to 100",
    )
    try:  # DB-132: returned, not printed: stdout is process-wide, a lock is not
        with FIND_LOCK:
            return 200, search.find.find_data(
                repo, " ".join(text.split()), int(limit or 10)
            )
    except search.lookup.RecallError as e:
        return 500, {"error": str(e) or "find failed"}


# ---- the user's visits --------------------------------------------------------------

VISIT_LOCK: threading.Lock = threading.Lock()  # two tabs that post at once
VISITS_KEPT: int = 100  # visits whose lines are known: for a page that stays open
# ponytail: at 8 bytes a ledger line half a million lines fit; beyond that only the
# times are kept and decide. Drop the lines of the oldest visit if a ledger gets there.
VISIT_BYTES: int = 1 << 22


def _visits(name: str) -> story.shapes.Visits:
    """The visit file `name` of STATE_DIR. A broken file counts as no earlier visit; in
    an older one, or when they are broken, `lines` and `had` are empty."""
    try:
        old: story.shapes.Visits = json.loads(viewer.running.read_small(
            viewer.running.STATE_DIR / name, VISIT_BYTES
        ) or b"{}")
    except (ValueError, RecursionError):
        old = {}
    # a file that something else wrote may hold a list
    was: story.shapes.Visits = old if isinstance(old, dict) else {}
    text, had = was.get("lines"), was.get("had")
    if (
        isinstance(text, str)
        and len(text) % constants.LINE_KEY == 0
        and isinstance(had, dict)
    ):
        return was
    return {**was, "lines": "", "had": {}}


def _lines_now(repo: Path, text: str) -> str:
    """`text`, the line keys known so far, and behind them those that are new in the
    ledger, each once."""
    n: int = constants.LINE_KEY
    try:
        keys: list[str] = story.overview.line_keys(repo)
    except OSError:  # no ledger to read just now
        keys = []
    known: list[str] = [text[k : k + n] for k in range(0, len(text), n)]
    return "".join(dict.fromkeys([*known, *keys]))


def note_visit(repo: Path) -> bool:
    """/api/visit: the user has the status page open now. Per computer and project
    STATE_DIR keeps `last`, the newest such moment, and `before`, where "since your
    last visit" starts: the old `last` once that visit is over
    (story.overview.visit_over), so a reload or a page left open moves nothing.
    Beside the times stand the ledger's lines, since those of a second computer come
    later than they are dated: `lines` all of them in the order in which they came,
    `had` how many there were at each visit (story.overview.lines_then). Whether it
    could be stored."""
    name: str = story.overview.visit_name(repo)
    with VISIT_LOCK:
        was: story.shapes.Visits = _visits(name)
        had: dict[str, int] = was["had"]
        now: datetime.datetime = datetime.datetime.now().astimezone()
        before: object = was.get("before")
        if _moment(was.get("last")) and story.overview.visit_over(was, now):
            before = was["last"]
        else:
            had.pop(str(was.get("last")), None)  # the same visit goes on
        text: str = _lines_now(repo, was["lines"])
        stamp: str = now.isoformat(timespec="seconds")
        count: int = len(text) // constants.LINE_KEY
        had = dict([*had.items(), (stamp, count)][-VISITS_KEPT:])
        if len(text) + 100 * VISITS_KEPT > VISIT_BYTES:
            text, had = "", {}
        return viewer.running.write_in_state_dir(name, json.dumps({
            "before": before if _moment(before) else "", "last": stamp,
            "had": had, "lines": text,
        })) is not None
