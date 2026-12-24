#!/usr/bin/env python3
"""rk story: how a project evolved, stage by stage, and where it is now.

Reads the derived index (search/index.py: tables entries, events) and builds the strip
(what happened since the user's last visit) and one digest per stage with its chapter
(why, result, turning points); nothing here folds the ledger or writes a file. Three
forms of the same data: `render_text` (the CLI), the `build` dict itself (`--format
json`, GET /api/story) and `render_html` (`--format html`: one self-contained page to
save, no script, no external URL). `thread` is the way from the
decisions of one stage to the proof; it is the only part of the story that asks git.

Usage:
  rk story [--repo DIR] [--stage S-n] [--since YYYY-MM-DD]
           [--format text|json|html] [--full | --all]
  rk trace <ID | PATH | COMMIT> [--repo DIR] [--up | --down] [--depth N]
           [--json]

`rk trace` walks the links of one entry (what led to it, what came of it), lists the
entries that touched or named one file, or says what a commit was for; same index,
nothing written.
"""

from __future__ import annotations

import argparse
import base64
import collections
import contextlib
import datetime
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path
from typing import Any

from research_kit.scripts import constants, ledger
from research_kit.scripts.ledger import core, git, search, story

COMMANDS: tuple[str, ...] = ("story", "trace")  # the names rk.py hands to main()

CLOSED: tuple[str, ...] = ("done", "dropped", "superseded", "shelved")
DAY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SPEC_WORD_RE: re.Pattern[str] = re.compile(r"\bspec(s|ification)?\b", re.I)
APPROVED_RE: re.Pattern[str] = re.compile(r"approv", re.I)
TITLE_MAX: int = 100  # clip of a title in the story (concepts 5: 100, not 80)
CUT_MIN: int = 110  # a shortened title keeps at least this many characters
CUT_MAX: int = 140  # and is cut at a word end before this
FILE_LINES: int = 300  # a file shows only with added and removed lines below this
LIST_MAX: int = 5  # entries per list kept in the data; text shows TEXT_MAX
TEXT_MAX: int = 3
RUNNING_MAX: int = 10  # running entries named in the now block
TEXT_CHAPTERS: int = 12  # newest stages printed as a chapter; older ones: one line
TEXT_WIDTH: int = 100  # where the lines of strip and chapters wrap
STRIP_LINES: int = 12  # items of the strip that text and page print
SILENT_IDS: int = 10  # decisions without a follow-up named in a thread's one line
COMMITS_SHOWN: int = 4  # commits of a piece of work named in a thread
HTML_OPEN_CLOSED: int = 3  # newest closed stages unfolded in the page
HTML_MONTHS: int = 12  # older months fold to one line each
STRIP_STAGES: int = 40  # stage bars in the page's time strip
RELEASES_SHOWN: int = 4  # in the `releases:` line; --all lists them all
WORK: tuple[str, ...] = ("task", "debt", "deferred")  # what ends finished or dropped
VISIT_GAP: datetime.timedelta = datetime.timedelta(minutes=30)  # ends a visit
VISIT_DAYS: int = 7  # what the strip shows while no earlier visit is known
ITEMS_MAX: int = 1000  # changes in the strip's data: a busy week, all of it
# where the viewer keeps its files, and so the user's visits (viewer/server.py, a test
# compares)
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"

Rows = list[tuple[str, list[str]]]  # what text and page print: a label, its lines
_KINDS: tuple[tuple[str, str, str], ...] = (  # of the strip: what matters first
    ("release", "release", "releases"),  # kind, the words for one and for more
    ("stage", "stage opened or closed", "stages opened or closed"),
    ("decision", "decision", "decisions"), ("event", "event noted", "events noted"),
    ("dropped", "dropped or put aside", "dropped or put aside"),
    ("done", "finished", "finished"),
)


# ---- days, titles and counts --------------------------------------------------------


def _when(ts: str) -> datetime.datetime | None:
    """The moment `ts` names, in local time; None for what is none."""
    return git.commits._when(ts)


def _day(ts: str) -> str:
    """`YYYY-MM-DD` of a timestamp or date; '' when it has none."""
    d: str = ts[:10]
    return d if DAY_RE.match(d) else ""


def _minute(ts: str) -> str:
    """`YYYY-MM-DD HH:MM` in local time; the day alone of what has no time."""
    at: datetime.datetime | None = _when(ts) if len(ts) > 10 else None
    return at.astimezone().strftime("%Y-%m-%d %H:%M") if at else _day(ts)


def _clip(text: str, width: int = TITLE_MAX) -> str:
    """`text` on one line of at most `width` characters."""
    one: str = " ".join(text.split())
    return one if len(one) <= width else one[: width - 3].rstrip() + "..."


def _cut(text: str, keep: int = CUT_MIN, hard: int = CUT_MAX) -> str:
    """`text` as is when short; else cut at the first word end at `keep` or more
    characters (no later than `hard`) and closed with `...`."""
    one: str = " ".join(text.split())
    if len(one) <= keep:
        return one
    at: int = one.find(" ", keep)
    return one[: at if 0 < at <= hard else hard].rstrip() + "..."


def _sentence(text: str) -> str:
    """First sentence of a description, on one line."""
    one: str = " ".join(text.split())
    m: re.Match[str] | None = re.match(r"(.+?[.!?])(\s|$)", one)
    return _clip(m.group(1) if m else one, 160)


def _count(n: int, word: str, many: str = "") -> str:
    """`1 task`, `3 tasks`; `many`: the word for more than one when an s is not it."""
    return f"{n} {word if n == 1 else many or word + 's'}"


def _brief(e: dict[str, Any]) -> dict[str, Any]:
    """The few fields of an entry that a story line needs."""
    return {
        "id": e["id"], "type": e["type"], "status": e["status"],
        "owner": e["owner"], "title": _clip(e["title"]),
    }


def _ref(e: core.model.Entry | None) -> dict[str, str]:
    """Id and title of an entry, {} for none."""
    return {"id": e.id, "title": _clip(e.title, 160)} if e else {}


def _pinned(e: core.model.Entry) -> bool:
    """Whether the ledger itself holds `e` as pinned."""
    return e.extra.get("pin") is True


def _replaced(e: core.model.Entry) -> str:
    """What became of a superseded decision."""
    return f"replaced by {e.extra.get('superseded_by', '?')}"


# ---- what the index holds -----------------------------------------------------------


def _all(con: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    """Rows as dicts, whatever the connection's row factory is."""
    cur: sqlite3.Cursor = con.execute(sql)
    names: list[str] = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _entries(con: sqlite3.Connection) -> core.model.State:
    """The entries as the ledger's own functions want them, in ledger order."""
    return {
        r["id"]: core.model.Entry(**json.loads(r["json"]))
        for r in _all(con, "SELECT id, json FROM entries ORDER BY first_line")
    }


def _home(con: sqlite3.Connection) -> Path:
    """The repo whose ledger the index `con` holds."""
    (path,) = _all(con, "SELECT value FROM meta WHERE key = 'ledger_path'")
    return Path(path["value"]).parents[1]


def _prefixes(repo: Path) -> dict[str, str]:
    """{type: id prefix} of the project, pm/kinds included; rk's own types when a
    file there cannot be read."""
    try:
        return core.model.known_types(repo)
    except (OSError, ValueError, core.model.LedgerError):
        return ledger.constants.BUILTIN_TYPES


class _Ledger:
    """The ledger of one story: its entries, its events, and who belongs to what."""

    def __init__(self, con: sqlite3.Connection) -> None:
        """Reads the index once; everything else is worked out from that."""
        self.state: core.model.State = _entries(con)
        self.rows: list[dict[str, Any]] = _all(
            con, "SELECT line, ts, ev, id, sid, status, keys FROM events ORDER BY line")
        self.home: Path = _home(con)
        self.prefixes: dict[str, str] = _prefixes(self.home)
        # rk's own events exist here, the project has no type of that name
        self.rk_events: bool = not core.model.own_event(self.home)
        self.stages: list[core.model.Entry] = []
        self.members: dict[str, list[core.model.Entry]] = {}  # by stage, "": none
        self.cites: collections.Counter[str] = collections.Counter()
        for e in self.state.values():
            if e.type == "stage":
                self.stages.append(e)
            else:
                self.members.setdefault(e.stage, []).append(e)
            # a replacement is no vote
            self.cites.update(set(e.links) - {str(e.extra.get("supersedes"))})
        self.of: dict[str, list[dict[str, Any]]] = {}  # the events of each entry
        for v in self.rows:
            self.of.setdefault(v["id"], []).append(v)
        # the event that gave an entry its present status
        self.ended: dict[str, dict[str, Any]] = {
            v["id"]: v for v in self.rows if v["status"]}
        self.releases: list[dict[str, Any]] = _releases(self)

    def imports(self, v: dict[str, Any]) -> bool:
        """Whether event `v` brought in an entry of an older system: it carries the day
        of the import, on which nothing happened."""
        return v["ev"] == "add" and bool(self.state[v["id"]].extra.get("imported"))

    def counts(self, ents: list[core.model.Entry]) -> dict[str, int]:
        """Entries per type, named by its id prefix (T, D, DB ...): most first, then by
        prefix. Not by the id: `rk set --type` keeps the one of the old type."""
        n: collections.Counter[str] = collections.Counter(
            self.prefixes.get(e.type) or e.id.rsplit("-", 1)[0] for e in ents)
        return dict(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))


# ---- releases -----------------------------------------------------------------------


def _releases(led: _Ledger) -> list[dict[str, Any]]:
    """Releases, newest first, with the `line` and `ts` of their moment and the event
    that marked them (`mark`).

    A release is an entry whose `extra` holds a string `milestone` (its name; set
    with `rk add|set --milestone`). Its date is its `date` field, else the day of
    the event that set the milestone. One record per name, the earliest entry."""
    found: dict[str, dict[str, Any]] = {}
    for e in led.state.values():
        r: dict[str, Any] | None = _release(led, e)
        if r and (r["name"] not in found or r["first"] < found[r["name"]]["first"]):
            found[r["name"]] = r
    return sorted(found.values(), key=lambda r: (r["date"], r["line"]), reverse=True)


def _release(led: _Ledger, e: core.model.Entry) -> dict[str, Any] | None:
    """The release that `e` marks; None when it marks none."""
    name: object = e.extra.get("milestone")
    if not isinstance(name, str) or not name:
        return None
    own: list[dict[str, Any]] = led.of.get(e.id, [])
    marks: list[dict[str, Any]] = [
        v for v in own if "milestone" in v["keys"].split(",")]
    if not marks:
        return None
    # a milestone is marked after the fact: the entry's own moment is its last
    # status event up to the mark (done; a decision added done: its add)
    settled: list[dict[str, Any]] = [
        v for v in own if v["status"] and v["line"] <= marks[-1]["line"]]
    moment: dict[str, Any] = (settled or marks)[-1]
    day: object = e.extra.get("date")
    return {
        "name": name, "id": e.id, "line": moment["line"], "ts": moment["ts"],
        "date": day if isinstance(day, str) and DAY_RE.match(day)
        else _day(moment["ts"]),
        "stage": e.id if e.type == "stage" else e.stage,
        "mark": marks[-1], "first": marks[0]["line"],
    }


def _since_release(led: _Ledger) -> dict[str, Any]:
    """What happened since the newest release: tasks that went done and decisions added
    on ledger lines after its moment; {} without one."""
    if not led.releases:
        return {}
    newest: dict[str, Any] = led.releases[0]
    after: list[dict[str, Any]] = [v for v in led.rows if v["line"] > newest["line"]]
    return {
        "name": newest["name"],
        "done": sum(
            v["status"] == "done" and led.state[v["id"]].type == "task" for v in after),
        "decisions": sum(
            v["ev"] == "add" and led.state[v["id"]].type == "decision" for v in after),
    }


# ---- the story as data --------------------------------------------------------------


def build(
    con: sqlite3.Connection, stage: str = "", since: str = "",
    repo: Path | None = None, visit: str = "", had: frozenset[str] | None = None,
) -> dict[str, Any]:
    """The story as JSON-ready data, from an open index (search.index.open_index).

    `stage`: only that stage's block (`stages` is empty for an unknown id).
    `since`: only stages that are open or planned, or have an event on or after
    that day. `releases`, `now`, `project`, `strip` and `unstaged` always describe
    the whole ledger. Stages are in ledger order (oldest first); a renderer may
    reverse them. `visit`: when the user looked last (`last_visit`), the strip
    starts there; `had`: the ledger's lines at that visit (`lines_then`), None when
    they are not known. `repo`: where the ledger is, for what changed since a result
    was checked. Runs no git."""
    if not con.in_transaction:
        # another session may log an entry between two of the queries below: in one
        # read transaction they all see the same state of the index
        con.execute("BEGIN")
        try:
            return build(con, stage, since, repo, visit, had)
        finally:
            con.execute("ROLLBACK")
    led: _Ledger = _Ledger(con)
    blocks: dict[str, dict[str, Any]] = {s.id: _block(led, s) for s in led.stages}
    again: dict[str, list[str]] = _again(led, repo)
    asked: list[dict[str, Any]] = [
        b for b in blocks.values() if _asked_for(b, stage, since)]
    for b in asked:
        b["chapter"] = _chapter(led, b, again[b["id"]])
    new: set[int] | None = None if had is None else _new_lines(led.rows, led.home, had)
    return {
        "version": 3,
        "query": {"stage": stage, "since": since},
        "project": _project(led),
        "releases": [
            {k: r[k] for k in ("name", "date", "id", "stage")} for r in led.releases
        ],
        "since_release": _since_release(led),
        "strip": _strip_data(led, _Strip(led, visit, new), again),
        "now": _now(led, blocks),
        "stages": asked,
        "unstaged": _unstaged(led),
    }


def _asked_for(b: dict[str, Any], stage: str, since: str) -> bool:
    """Whether block `b` belongs to a story of `stage` or `since` a day; a stage asked
    for by its id is there, however old."""
    if stage:
        return b["id"] == stage
    return not since or b["status"] == "planned" or b["open"] or b["last"] >= since


def _again(led: _Ledger, repo: Path | None) -> dict[str, list[str]]:
    """What of each stage's result to check again; reads the ledger only when a result
    was checked, and nothing without `repo`."""
    log: list[tuple[int, dict[str, object]]] = []
    if repo is not None and any(s.extra.get("result_check") for s in led.stages):
        log = core.store.read_events(repo)
    return {s.id: core.stage.changed_since_check(log, s) for s in led.stages}


def _project(led: _Ledger) -> dict[str, Any]:
    """The whole ledger in numbers."""
    days: set[str] = {_day(v["ts"]) for v in led.rows if not led.imports(v)} - {""}
    created: set[str] = {_day(e.created) for e in led.state.values()} - {""}
    return {
        "entries": len(led.state), "events": len(led.rows),
        "stages": len(led.stages),
        "first": min(created, default=""),
        "last": max(days, default=""),
        "active_days": len(days),
        "sessions": len({v["sid"] for v in led.rows if v["sid"]}),
    }


def _unstaged(led: _Ledger) -> dict[str, Any]:
    """What stands outside a stage: open entries first, newest first."""
    mem: list[core.model.Entry] = sorted(
        led.members.get("", []),
        key=lambda e: (not core.model._is_open(e), -core.model._num(e.id)),
    )
    return {
        "entries": len(mem),
        "by_type": led.counts(mem),
        "items": [_brief(vars(e)) for e in mem[:LIST_MAX]],
    }


# ---- the digest of a stage ----------------------------------------------------------


def _block(led: _Ledger, s: core.model.Entry) -> dict[str, Any]:
    """The digest of one stage: window, counts, decisions, what is left."""
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    start, to = _span(led, s, mem)
    # a later change to a closed stage's entry (a replaced decision) is the later
    # stage's activity, not this one's
    window: list[dict[str, Any]] = [
        v for i in (s.id, *(m.id for m in mem)) for v in led.of.get(i, [])
        if not led.imports(v) and (not to or _day(v["ts"]) <= to)
    ]
    days: set[str] = {_day(v["ts"]) for v in window} - {""}
    tok: Callable[[str], str] = core.model.sid_token  # D-497
    goal, spec, first_decision = _goal(s, mem)
    return {
        "id": s.id, "title": s.title, "status": s.status,
        "open": s.status == "open",
        "from": start, "to": to,
        "last": max(days, default=to or start),
        "claim": s.claim, "claim8": tok(s.claim),
        "entries": len(mem),
        "by_type": led.counts(mem),
        "active_days": len(days),
        "sessions": sorted({tok(v["sid"]) for v in window if v["sid"]}),
        "reopened": _reopened(led.of.get(s.id, [])),
        "goal": goal, "spec": spec, "first_decision": first_decision,
        "reason": _clip(str(s.extra.get("reason", ""))),
        "releases": [r["name"] for r in led.releases if r["stage"] == s.id],
        "made": _made(mem),
        **_decided(led, mem),
        **_left_open(mem),
        **_files(mem),
    }


def _span(
    led: _Ledger, s: core.model.Entry, mem: list[core.model.Entry]
) -> tuple[str, str]:
    """The first and the last day of stage `s`, "" for what it does not have: a planned
    stage has none, one that goes on no last."""
    if s.status == "planned":
        return "", ""
    own: list[dict[str, Any]] = led.of.get(s.id, [])
    start: str = _day(s.created)
    if not s.extra.get("imported"):
        opened: list[str] = [
            _day(v["ts"]) for v in own if v["status"] in ("open", "running")]
        start = (opened[0] if opened else "") or start
    if s.status not in CLOSED:
        return start, ""
    ends: list[str] = [
        _day(v["ts"]) for v in own if v["status"] in CLOSED and not led.imports(v)]
    if ends and ends[-1]:
        return start, ends[-1]
    return start, max({_day(m.created) for m in mem} - {""}, default=start)


def _reopened(own: list[dict[str, Any]]) -> int:
    """How often a stage with the events `own` was opened after it had ended."""
    over: list[bool] = [
        v["status"] in CLOSED for v in own if v["status"] in (*CLOSED, "open")]
    return sum(was and not now for was, now in zip(over, over[1:]))


def _goal(
    s: core.model.Entry, mem: list[core.model.Entry]
) -> tuple[str, dict[str, str], dict[str, str]]:
    """(goal, spec, first decision). The goal is only ever the stage entry's own
    description, and only when it says something (not `Stage after S-6.`). The
    spec is the stage's first user decision that approves a spec; the first
    decision is its first user decision: data for a reader, not a goal. Each of
    the two is {id, title}, or {} when there is none."""
    desc: str = _sentence(s.desc)
    thin: bool = len(desc.split()) < 5 or len(desc) < 25
    user: list[core.model.Entry] = [
        m for m in mem if m.type == "decision" and m.owner == "user"]
    spec: list[core.model.Entry] = [
        m for m in user
        if SPEC_WORD_RE.search(m.title) and APPROVED_RE.search(m.title)
    ]
    return (
        "" if thin else desc,
        _ref(spec[0] if spec else None), _ref(user[0] if user else None),
    )


def _made(mem: list[core.model.Entry]) -> dict[str, int]:
    """How many tasks are done, ended otherwise (dropped, superseded, shelved), or
    open."""
    tasks: list[core.model.Entry] = [m for m in mem if m.type == "task"]
    done: int = sum(t.status == "done" for t in tasks)
    left: int = sum(map(core.model._is_open, tasks))
    return {"done": done, "dropped": len(tasks) - done - left, "open": left}


def _decided(led: _Ledger, mem: list[core.model.Entry]) -> dict[str, Any]:
    """The decisions, pinned ones first, then the most cited, then the newest; and
    which replaced which."""
    decisions: list[core.model.Entry] = sorted(
        (m for m in mem if m.type == "decision"),
        key=lambda m: (not _pinned(m), -led.cites[m.id], -core.model._num(m.id)),
    )
    replaced: list[dict[str, object]] = [
        {"old": m.extra["supersedes"], "new": m.id}
        for m in mem if isinstance(m.extra.get("supersedes"), str)
    ]
    return {
        "decided": [
            {
                **_brief(vars(m)), "title": _clip(m.title, 160),  # the whole title
                "cites": led.cites[m.id], "pin": _pinned(m),
                "replaced_by": str(m.extra.get("superseded_by", "")),
            }
            for m in decisions[:LIST_MAX]
        ],
        "decided_total": len(decisions),
        "replaced": replaced[:LIST_MAX],
        "replaced_total": len(replaced),
    }


def _left_open(mem: list[core.model.Entry]) -> dict[str, Any]:
    """What is not finished: the user's entries first, then the newest."""
    left: list[core.model.Entry] = sorted(
        filter(core.model._is_open, mem),
        key=lambda m: (m.owner != "user", -core.model._num(m.id)),
    )
    return {
        "left_open": [_brief(vars(m)) for m in left[:LIST_MAX]],
        "left_open_total": len(left),
    }


def _files(mem: list[core.model.Entry]) -> dict[str, Any]:
    """The files that changed most, and how many of the done tasks say which they
    changed."""
    changed: dict[str, dict[str, int]] = {}
    files: list[Any] = [f for m in mem for f in m.files]
    for f in files:
        c: dict[str, int] = changed.setdefault(f["path"], {"add": 0, "del": 0})
        c["add"] += max(f["add"], 0)  # -1 is a binary file: no lines
        c["del"] += max(f["del"], 0)
    # only a file that gained and lost lines, both under FILE_LINES, tells a human
    # something: a new file of thousands of lines does not
    top: list[dict[str, Any]] = [
        {"path": p, **c}
        for p, c in sorted(
            changed.items(), key=lambda kv: (-(kv[1]["add"] + kv[1]["del"]), kv[0]))
        if 0 < c["add"] < FILE_LINES and 0 < c["del"] < FILE_LINES
    ]
    done: list[bool] = [
        bool(m.files) for m in mem if m.type == "task" and m.status == "done"]
    return {
        "files": top[:LIST_MAX],
        "files_more": max(len(top) - LIST_MAX, 0),
        "files_coverage": [sum(done), len(done)],
    }


# ---- where the project is now -------------------------------------------------------


def _now(led: _Ledger, blocks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Open stages with who claims them, what runs, what waits for the user and
    their decisions (pinned first); planned stages; running entries that belong
    to no open stage."""
    open_ids: list[str] = [s.id for s in led.stages if s.status == "open"]
    loose: list[dict[str, Any]] = [
        {**_brief(vars(m)), "stage": k}
        for k, ms in led.members.items() if k not in open_ids
        for m in ms if m.status == "running"
    ]
    return {
        "stages": [_now_stage(led, led.state[i], blocks[i]) for i in open_ids],
        "planned": [
            {"id": s.id, "title": s.title}
            for s in led.stages if s.status == "planned"
        ],
        "other_running": loose[:RUNNING_MAX],
        "other_running_total": len(loose),
    }


def _now_stage(led: _Ledger, s: core.model.Entry, b: dict[str, Any]) -> dict[str, Any]:
    """What goes on in open stage `s`, whose digest is `b`."""
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    running: list[dict[str, Any]] = [
        {**_brief(vars(m)), "started": _day(m.started)}
        for m in mem if m.status == "running"
    ]
    waits: list[dict[str, Any]] = [
        _brief(vars(m)) for m in mem
        if m.status in ("open", "staged") and m.owner == "user"
        and m.type != "decision"
    ]
    claims: list[str] = [v["ts"] for v in led.of.get(s.id, []) if v["ev"] == "claim"]
    return {
        "id": s.id, "title": s.title, "claim": s.claim,
        "claim8": core.model.sid_token(s.claim),  # D-497
        "since": _day(claims[-1]) if s.claim and claims else "",
        "running": running[:RUNNING_MAX], "running_total": len(running),
        "needs_you": waits[:LIST_MAX], "needs_you_total": len(waits),
        "goal": b["goal"], "spec": b["spec"],
        "decided": b["decided"][:TEXT_MAX],
        "decided_total": b["decided_total"],
    }


# ---- the user's visits --------------------------------------------------------------


def visit_name(repo: Path) -> str:
    """The file in STATE_DIR with the user's visits to the status page of `repo`."""
    key: str = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()
    return f"visit-{key[:16]}.json"


def visit_over(d: dict[str, Any], now: datetime.datetime) -> bool:
    """Whether the newest visit (`last`) of the visit file `d` has ended: a reload or a
    page left open belongs to it. One in the future: the clock was wrong then, its
    lines (`had`) are right."""
    last: datetime.datetime | None = _when(d["last"])
    return last is not None and (now - last > VISIT_GAP or (
        last - now > VISIT_GAP and d["last"] in d.get("had", {})))


def last_visit(repo: Path, folder: Path) -> str:
    """When the user last looked at the status page, from the file that the viewer
    writes into `folder`: the newest visit, or the one before it while that one goes on;
    "" when it is not known."""
    try:
        d: Any = json.loads((folder / visit_name(repo)).read_text(encoding="utf-8"))
        at: object = d["before"]
        if isinstance(d.get("last"), str) and visit_over(
            d, datetime.datetime.now().astimezone()
        ):
            at = d["last"]
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return ""
    return at if isinstance(at, str) and _when(at) else ""


def lines_then(repo: Path, folder: Path, visit: str) -> frozenset[str] | None:
    """The lines the ledger had at `visit`, as `line_keys` names them; None when the
    visit file does not say (an older file, a visit long ago). The file holds every
    line in the order in which it came here (`lines`) and how many there were at each
    visit (`had`)."""
    try:
        d: Any = json.loads((folder / visit_name(repo)).read_text(encoding="utf-8"))
        n, text = d["had"][visit], d["lines"]
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None
    size: int = constants.LINE_KEY
    if type(n) is not int or not isinstance(text, str) or not (
        0 <= n * size <= len(text)
    ):
        return None
    return frozenset(text[k : k + size] for k in range(0, n * size, size))


def _keyed(repo: Path) -> list[tuple[str, bytes]]:
    """Each line of the ledger with its short hash, in the order of the file."""
    raw: bytes = (repo / ledger.constants.LEDGER_REL).read_bytes()
    size: int = constants.LINE_KEY // 4 * 3  # base64: four characters for three bytes
    return [
        (base64.b64encode(hashlib.sha256(x).digest()[:size]).decode(), x)
        for x in map(bytes.strip, raw.removeprefix(b"\xef\xbb\xbf").split(b"\n"))
    ]


def line_keys(repo: Path) -> list[str]:
    """The hashes of the ledger's lines: they tell which lines were here at a visit,
    also after a merge moved them."""
    return [key for key, _ in _keyed(repo)]


def _new_lines(
    rows: list[dict[str, Any]], repo: Path, had: frozenset[str]
) -> set[int]:
    """The `line` of those `rows` of the index that are not among the lines `had`. A
    line is found by its time and its entry, not by its number: the index may number
    lines otherwise than the file, and the entry may have another id by now (then all
    of that moment count)."""
    at: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for v in rows:
        at.setdefault((v["ts"], v["ev"]), []).append(v)
    out: set[int] = set()
    for key, text in _keyed(repo):
        if key in had:
            continue
        try:
            new: Any = json.loads(text)
        except ValueError:  # an empty line, or one that is still being written
            continue
        same: list[dict[str, Any]] = at.get((new.get("ts"), new.get("ev")), [])
        out.update(
            v["line"] for v in [v for v in same if v["id"] == new.get("id")] or same)
    return out


# ---- the status page: the strip (D-637) ---------------------------------------------


def _happened(
    e: core.model.Entry, v: dict[str, Any], was: str, events: bool
) -> tuple[str, str]:
    """(kind, what) of ledger line `v`, which gives entry `e` a status; `was`: the one
    before. `events`: rk's own events exist here (`own_event`)."""
    now: str = v["status"]
    again: bool = was in CLOSED
    what: str = {
        "open": "added" if v["ev"] == "add" else "reopened" if again
        else "back to open",
        "running": "started", "done": "finished", "shelved": "put aside",
    }.get(now, now)
    if e.type == "decision":
        own: dict[str, str] = {"superseded": _replaced(e), "done": "decided"}
        return "decision", own.get(now, what)
    if e.type == "stage" and now != "planned":
        own = {"open": what if again else "opened", "done": "closed"}
        return "stage", own.get(now, what)
    if e.type == "event" and events:
        return "event", "happened" if now == "done" else what
    if e.type in WORK and now in CLOSED:
        return "done" if now == "done" else "dropped", what
    return "other", what


class _Strip:
    """What happened since a visit: of each entry the newest change of each kind."""

    def __init__(self, led: _Ledger, visit: str, new: set[int] | None) -> None:
        """Reads the events since `visit` (not known: since the start of the day seven
        days ago). `new`: the lines that were not here then (`_new_lines`); they count
        whatever their date, since those of a second computer come later. Without it the
        time decides, and a visit dated ahead of the clock is none."""
        now: datetime.datetime = datetime.datetime.now().astimezone()
        then: datetime.datetime | None = _when(visit)
        week: datetime.datetime = now - datetime.timedelta(days=VISIT_DAYS)
        self.led: _Ledger = led
        self.ahead: bool = then is not None and then > now
        self.known: bool = then is not None and not (self.ahead and new is None)
        self.new: set[int] | None = new if self.known else None
        self.since: str = visit if self.known else week.replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        self.start: datetime.datetime = _when(self.since) or week
        # (id, kind): its moment, its line, the item
        self.found: dict[
            tuple[str, str], tuple[datetime.datetime, int, dict[str, Any]]] = {}
        self._read()

    def _read(self) -> None:
        """Fills `found` from the events, in the order of the ledger."""
        was: dict[str, str] = {}
        for v in self.led.rows:
            e: core.model.Entry = self.led.state[v["id"]]
            if not v["status"]:
                continue
            if not self.led.imports(v):
                for end in ("done", "dropped"):  # open again: it did not end
                    self.found.pop((e.id, end), None)
                kind, what = _happened(e, v, was.get(e.id, ""), self.led.rk_events)
                self._put(e, kind, what, v)
            was[e.id] = v["status"]
        for eid, kind in list(self.found):
            if kind == "event" and self.led.state[eid].status == "dropped":
                del self.found[eid, kind]  # logged by mistake
        for r in self.led.releases:  # when it was marked, not when it was decided
            if not self.led.imports(r["mark"]):
                e = self.led.state[r["id"]]
                self._put(e, "release", f"released {r['name']}", r["mark"])

    def _put(
        self, e: core.model.Entry, kind: str, what: str, v: dict[str, Any]
    ) -> None:
        """Notes event `v` of `e`, unless it was there at the visit."""
        at: datetime.datetime | None = _when(v["ts"])
        if at is None:
            return
        older: bool = at < self.start
        if older if self.new is None else v["line"] not in self.new:
            return
        if older and not self.ahead:
            what += ", arrived since"
        self.found[e.id, kind] = (at, v["line"], {
            "ts": v["ts"], "kind": kind, "what": what, **_ref(e), "stage": e.stage,
            "shown": kind != "other" and (kind != "event" or _pinned(e)),
        })

    def items(self) -> list[dict[str, Any]]:
        """All that was found, oldest first."""
        return [x for _, _, x in sorted(self.found.values(), key=lambda f: f[:2])]


def _strip_data(
    led: _Ledger, strip: _Strip, again: dict[str, list[str]]
) -> dict[str, Any]:
    """What happened since the visit, what we were on, the next step, and what waits for
    the user."""
    items: list[dict[str, Any]] = strip.items()
    on: core.model.Entry | None = _noted(led, strip.start)
    return {
        "since": strip.since, "known": strip.known,
        "on": {} if on is None else {
            "id": on.id, "title": on.title, "stage": on.stage, "ts": on.created},
        "next": "" if on is None else str(on.extra["next"]),
        "items": _kept(items), "items_total": len(items),
        "counts": dict(collections.Counter(x["kind"] for x in items)),
        "needs": _needs(led, again),
        "put_off": sum(  # the user's questions for later: no need now, but there
            e.owner == "user" and e.type == "deferred"
            and core.status._shown_open(led.state, e)
            for e in led.state.values()),
    }


def _kept(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """At most ITEMS_MAX of `items`, in their order. The places go to what is shown by
    default, by kind, then to the newest: starts push out no release, and events nobody
    marked no finished work."""
    order: list[str] = [*(kind for kind, _, _ in _KINDS), "other"]
    first: list[int] = sorted(
        range(len(items)),
        key=lambda k: (not items[k]["shown"], order.index(items[k]["kind"]), -k),
    )
    return [items[k] for k in sorted(first[:ITEMS_MAX])]


def _noted(led: _Ledger, start: datetime.datetime) -> core.model.Entry | None:
    """The newest event that names a next step; `start` stands for a date that cannot be
    read."""
    return max(
        (e for e in led.state.values() if led.rk_events and e.type == "event"
         and e.status != "dropped" and e.extra.get("next")),
        key=lambda e: (_when(e.created) or start, e.lines[0]), default=None,
    )


def _needs(led: _Ledger, again: dict[str, list[str]]) -> list[dict[str, str]]:
    """What waits for the user: their open entries, but none put aside on purpose;
    then the open stages that only lack the sign-off."""
    mine: list[tuple[core.model.Entry, str]] = [
        (e, f"{e.type} for you, {e.status}") for e in led.state.values()
        if e.owner == "user" and e.type not in ("deferred", "stage")
        and core.status._shown_open(led.state, e)
    ] + [
        (s, "its result is checked and waits for your sign-off") for s in led.stages
        if s.status == "open" and not core.stage.result_gap(s) and not again[s.id]
    ]
    return [{**_ref(e), "stage": e.stage, "why": why} for e, why in mine]


# ---- the status page: the chapters (D-637) ------------------------------------------


def _chapter(led: _Ledger, b: dict[str, Any], again: list[str]) -> dict[str, Any]:
    """Why the stage of block `b` was opened, its result, its turning points and what is
    left; `again`: what of the result to check again."""
    s: core.model.Entry = led.state[b["id"]]
    mem: list[core.model.Entry] = led.members.get(s.id, [])
    f: dict[str, str] = core.stage.stage_texts(s)
    result, checked = _result(s, f.get("result", ""))
    turns: _Turns = _Turns(led, s)
    picked: list[core.model.Entry] = [
        led.state[i] for i in f.get("turns", "").split(", ") if i in led.state]
    proofs: list[str] = [
        core.status.proof(e) for e in mem if e.type == "task" and e.status == "done"]
    old: int = proofs.count(ledger.constants.NOT_RECORDED)
    unchecked: int = proofs.count(ledger.constants.NOT_CHECKED)
    return {
        "why": f.get("why", ""), "why_by": f.get("why_by", ""),
        "why_from": [i for i in f.get("why_from", "").split(", ") if i],
        "result": result, "checked": checked, "unchecked": f.get("unchecked", ""),
        "again": again,
        "turns": [{**_ref(e), "how": turns.how(e)} for e in picked or turns.among(mem)],
        "turns_picked": bool(picked),
        "dropped": [
            _ref(e) for e in mem
            if e.type in WORK and e.status in ("dropped", "shelved", "superseded")
        ],
        "open": b["left_open_total"],
        "to_do": sum(
            e.type == "decision" and e.status == "done"
            and core.status.decision_state(led.state, e) == "to do" for e in mem),
        "proof": [len(proofs) - old - unchecked, len(proofs)],
        "unrecorded": old,
        "finished": dict(collections.Counter(  # beside the tasks, by type
            e.type for e in mem if e.type != "task" and _finished(e, led.rk_events))),
        "corrections": f.get("corrections", "").splitlines(),
    }


def _result(s: core.model.Entry, said: str) -> tuple[list[dict[str, Any]], str]:
    """The sentences of the result of `s` and whether it was checked ("yes", "not
    checked", NOT_RECORDED, "" for no result). `said`: the result as rk show has it."""
    if s.status in ("dropped", "shelved"):  # it has a reason instead of a result
        why: str = str(s.extra.get("reason", ""))
        return [{"text": why, "ids": [], "verdict": ""}] if why else [], ""
    result: list[dict[str, Any]] = [
        {"text": text, "ids": ids, "verdict": v}
        for text, ids, v in core.stage.sentences(s)
    ]
    if said == ledger.constants.NOT_RECORDED:
        return result, said
    if not result and s.status != "done":
        return result, ""
    return result, "not checked" if core.stage.result_gap(s) else "yes"


def _finished(e: core.model.Entry, events: bool) -> bool:
    """`e` is work that ended finished: no decision, no stage and none of rk's own
    events (`events`: they exist here), which are `done` from the start."""
    return e.status == "done" and e.type not in ("decision", "stage") and not (
        events and e.type == "event")


class _Turns:
    """Finds the turning points of a stage: releases, and decisions and tasks that were
    replaced, dropped, put aside or pinned."""

    def __init__(self, led: _Ledger, s: core.model.Entry) -> None:
        """For stage `s`."""
        self.led: _Ledger = led
        self.s: core.model.Entry = s
        self.names: dict[str, str] = {
            r["id"]: r["name"] for r in led.releases if r["stage"] == s.id}

    def how(self, e: core.model.Entry) -> str:
        """What made `e` a turning point, "" for nothing."""
        if e.id in self.names:
            return f"released {self.names[e.id]}"
        if e.type == "decision" and e.status == "superseded":
            return _replaced(e)
        if e.status in ("dropped", "superseded", "shelved"):
            return "put aside" if e.status == "shelved" else "dropped"
        return "pinned" if _pinned(e) else ""

    def among(self, mem: list[core.model.Entry]) -> list[core.model.Entry]:
        """The last TURNS_MAX turning points in the stage with the entries `mem`."""
        turns: list[core.model.Entry] = [e for e in (self.s, *mem) if self._is_turn(e)]
        return sorted(turns, key=self._at)[-ledger.constants.TURNS_MAX :]

    def _at(self, e: core.model.Entry) -> tuple[datetime.datetime, int]:
        """When `e` got its present status; the time counts, not the place in the
        file: the lines of a second computer come later."""
        v: dict[str, Any] = self.led.ended.get(e.id, {"ts": "", "line": 0})
        never: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.timezone.utc)
        return _when(v["ts"]) or never, v["line"]

    def _is_turn(self, e: core.model.Entry) -> bool:
        """Whether `e` is a turning point of the stage, not of a later one."""
        if e.id in self.names:
            return True
        if e.type != "task" and (e.type != "decision" or e.status == "dropped"):
            return False
        if not self.how(e):
            return False
        late: bool = (  # it ended after its stage did: no turn of that stage
            self.s.status in CLOSED and e.status in CLOSED and e.status != "done"
            and self.led.ended.get(e.id, {}).get("ev") != "add"
            and self._at(e) > self._at(self.s)
        )
        return not late


# ---- thread: from the decisions of a stage to the proof (D-637) ---------------------


class _Reasons:
    """Finds the reason of a piece of work, as `git.commits.gaps` counts one."""

    def __init__(self, state: core.model.State, events: bool) -> None:
        """`events`: rk's own events exist here (`own_event`)."""
        self.state: core.model.State = state
        self.rank: dict[str, int] = {i: k for k, i in enumerate(state)}
        self.named: dict[str, str] = {}  # work -> the decision that says it follows
        self.linked: dict[str, str] = {}  # work -> the debt or event that links it
        self.other: set[str] = {
            e.id for e in state.values() if e.type == "debt"
            or (e.type == "event" and events and e.status != "dropped")
        }
        for e in state.values():
            if e.type == "decision":
                for i in core.model.then_ids(e):
                    self.named.setdefault(i, e.id)
            elif e.id in self.other:
                for i in e.links:
                    self.linked.setdefault(i, e.id)

    def _links(self, i: str) -> list[str]:
        """The entries that `i` links, in ledger order."""
        links: list[str] = [x for x in self.state[i].links if x in self.rank]
        return sorted(links, key=lambda x: self.rank[x])

    def _own(self, i: str) -> str:
        """The reason that `i` has itself, "" for none: a decision that names it or that
        it links, else a debt or an event at either end of a link."""
        mine: list[str] = self._links(i)
        return (
            self.named.get(i)
            or next((x for x in mine if self.state[x].type == "decision"), "")
            or next((x for x in mine if x in self.other), "")
            or self.linked.get(i, "")
        )

    def of(self, eid: str) -> tuple[str, str]:
        """(the reason of `eid`, the linked task it comes through or ""): its own, else
        that of a task it links; ("", "") for none."""
        seen: set[str] = set()
        todo: list[tuple[str, str]] = [(eid, "")]
        for i, via in todo:  # grows while it is walked: the nearest reason first
            if i in seen:
                continue
            seen.add(i)
            if own := self._own(i):
                return own, via
            todo += [
                (x, via or x) for x in self._links(i) if self.state[x].type == "task"]
        return "", ""


class _Commits:
    """The commits of each piece of work, as git has them now."""

    def __init__(self, repo: Path, state: core.model.State, base: str) -> None:
        """Asks git; `base`: the base branch, where work belongs in the end."""
        self.base: str = base
        self.places: dict[str, Any] | None = git.commits.places(repo)  # None: no answer
        self.full: dict[str, list[str]] = {}  # the hashes in it by their first four
        for h in self.places or {}:
            self.full.setdefault(h[:4], []).append(h)
        self.naming: dict[str, list[str]] = {}  # task -> commits that name it
        for c in reversed(git.commits.commits(repo, state, older=True)):  # oldest first
            for i in c.tasks:
                self.naming.setdefault(i, []).append(c.hash)

    def of(self, w: core.model.Entry) -> list[dict[str, str]]:
        """Those that name `w`, then the recorded ones git has elsewhere. One that is
        in no branch any more only when there is no other: a rebase replaced it."""
        have: list[str] = self.naming.get(w.id, [])
        more: list[dict[str, str]] = [
            self._marked(h, w.id) for h in w.commits
            if not any(x.startswith(h) for x in have)
        ]
        return [self._marked(h, w.id) for h in have] + [
            c for c in more if c["date"] or not have]

    def _marked(self, h: str, eid: str) -> dict[str, str]:
        """Commit `h` of entry `eid`, with a mark unless it is on the base branch or
        on the entry's own one."""
        if self.places is None:
            return _commit(h)
        at: str = next((x for x in self.full.get(h[:4], []) if x.startswith(h)), "")
        if not at:
            return _commit(h, mark="not in git now")
        c, on = self.places[at]
        off: str = "" if on & {"", eid} else f"not on {self.base}"
        return _commit(c.short, c.date, c.subject, off)


def _commit(
    short: str, date: str = "", subject: str = "", mark: str = ""
) -> dict[str, str]:
    """A commit in a thread; `mark` says what is odd about where it is."""
    return {"short": short, "date": date, "subject": subject, "mark": mark}


def thread(con: sqlite3.Connection, repo: Path, sid: str) -> dict[str, Any]:
    """The way from the decisions of stage `sid` to the work, its commits and how we
    know it worked; `sid` "": what stands outside a stage. Asks git. KeyError for an
    id that is no stage."""
    state: core.model.State = _entries(con)
    if sid and (sid not in state or state[sid].type != "stage"):
        raise KeyError(sid)
    lacks: dict[str, Any] = git.commits.gaps(repo, state, True, sid)
    bare: set[str] = {x["id"] for x in lacks["no_reason"]}
    events: bool = not core.model.own_event(repo)
    mine: list[core.model.Entry] = [
        e for e in state.values() if e.stage == sid and e.type != "stage"]
    decided: list[core.model.Entry] = [e for e in mine if e.type == "decision"]
    work: dict[str, None] = dict.fromkeys([
        *(e.id for e in mine if e.type == "task"),
        # what follows from a decision elsewhere stands here too
        *(i for d in decided for i in core.model.then_ids(d) if i in state),
    ])
    rows: dict[str, list[dict[str, Any]]] = {
        e.id: [] for e in decided if e.extra.get("then")}
    commits: _Commits = _Commits(repo, state, lacks["base"])
    reasons: _Reasons = _Reasons(state, events)
    for i in work:
        because, via = reasons.of(i)
        rows.setdefault(because, []).append(
            _work_row(state, state[i], commits.of(state[i]), via))
    # outside a stage commits are asked for their task from the hook on, as rk trail
    judged: dict[str, Any] = lacks if sid else git.commits.gaps(repo, state)
    origin: str = str(state[sid].extra.get("why_from", "")) if sid else ""
    return {
        "stage": sid, "why": judged["why"],  # why no commits were judged, or ""
        "origin": [
            {**_ref(state[i]), "by": state[i].owner}
            for i in origin.split(", ") if i in state
        ],
        "rows": [_row(state, i, rows[i], bare) for i in (*state, "") if i in rows],
        "silent": [
            _ref(e) for e in decided if e.id not in rows and e.status != "dropped"],
        "rest": [  # finished and in no row, as a debt repaired on the way
            {**_ref(e), "type": e.type} for e in mine
            if _finished(e, events) and e.id not in rows and e.id not in work
        ],
        "commits": [] if sid else [
            _commit(c["short"], c["date"], c["subject"]) for c in judged["gaps"]],
    }


def _work_row(
    state: core.model.State, w: core.model.Entry, commits: list[dict[str, str]],
    via: str,
) -> dict[str, Any]:
    """A piece of work under its reason, which it may have `via` another task."""
    return {
        **_ref(w), "status": core.status.shown_status(state, w), "by": w.owner,
        "commits": commits, "files": len({x["path"] for x in w.files}),
        "proof": core.status.proof(w), "via": via,
    }


def _row(
    state: core.model.State, did: str, work: list[dict[str, Any]], bare: set[str]
) -> dict[str, Any]:
    """One row of a thread: the reason `did` ("": none), what became of it, its work
    and what is missing. `bare`: the tasks without a reason."""
    said: dict[str, Any] = {"decision": {}, "because": "", "then": "", "state": ""}
    if did:
        d: core.model.Entry = state[did]
        said["decision"] = {
            **_ref(d), "type": d.type, "by": d.owner, "stage": d.stage}
        if d.type == "decision":
            said.update(_became(state, d))
        elif d.type != "event":
            said["state"] = core.status.shown_status(state, d)
    gaps: list[str] = [x for x in ("to do", "partly dropped") if x == said["state"]]
    if any(
        w["proof"] == ledger.constants.NOT_CHECKED and state[w["id"]].type == "task"
        for w in work
    ):
        gaps.append("not checked")
    if not did and any(w["id"] in bare for w in work):
        gaps.append("no reason")
    return {**said, "work": work, "gaps": gaps}


def _became(state: core.model.State, d: core.model.Entry) -> dict[str, str]:
    """Why decision `d` was made, what followed in words (work has its own lines), and
    where it stands."""
    then: str = str(d.extra.get("then", ""))
    now: str = d.status
    if now == "done":
        now = core.status.decision_state(state, d)
    return {
        "because": str(d.extra.get("because") or ledger.constants.NOT_RECORDED),
        "then": "" if core.model.then_ids(d) else then.partition(":")[2].strip(),
        "state": _replaced(d) if now == "superseded" else now,
    }


# ---- text: the block of a stage -----------------------------------------------------


def first_line(b: dict[str, Any]) -> str:
    """The frozen first line of a stage block (R21):
    `S-8 06-x (2026-11-20 .. 2026-12-08, done) 61 entries: 38 T, 14 D`."""
    parts: list[str] = []
    if b["from"]:
        parts.append(b["from"] + " .." + (" " + b["to"] if b["to"] else ""))
    parts.append(b["status"])
    if b["open"] and b["claim8"]:
        parts.append("claimed " + b["claim8"])
    line: str = f"{b['id']} {b['title']} ({', '.join(parts)})"
    if b["entries"]:
        line += f" {b['entries']} entries: {_by_type(b)}"
    return line


def _by_type(b: dict[str, Any]) -> str:
    """`38 T, 14 D`: the entries of a block by the prefix of their type."""
    return ", ".join(f"{n} {p}" for p, n in b["by_type"].items())


def _tags(d: dict[str, Any]) -> list[str]:
    """Why a decision is listed: `pin`, `<n> cites`, `replaced by D-n`."""
    tags: list[str] = []
    if d.get("pin"):
        tags.append("pin")
    if d.get("cites"):
        tags.append(_count(d["cites"], "cite"))
    if d.get("replaced_by"):
        tags.append(f"replaced by {d['replaced_by']}")
    return tags


def _listing(label: str, items: list[str], total: int, more: str) -> list[str]:
    """`  label: first` then the rest of the first TEXT_MAX aligned under it; a last
    line says how many more there are and what lists them."""
    if not items:
        return []
    pad: str = " " * (len(label) + 4)
    shown: list[str] = items[:TEXT_MAX]
    out: list[str] = [f"  {label}: {shown[0]}"] + [pad + x for x in shown[1:]]
    if total > len(shown):
        out.append(f"{pad}(+{total - len(shown)} more: {more})")
    return out


def _facts(b: dict[str, Any], sessions: list[str]) -> str:
    """What was made in a stage; `sessions`: their names as text or page show them."""
    m: dict[str, int] = b["made"]
    facts: list[str] = [
        f"tasks {m['done']} done, {m['dropped']} dropped, {m['open']} open",
        f"{b['active_days']} active days",
    ]
    if sessions:
        facts.append("sessions " + " ".join(sessions))
    if b["reopened"]:
        facts.append(f"reopened {b['reopened']}x")
    return "; ".join(facts)


def _trail(b: dict[str, Any]) -> str:
    """How many of the done tasks the files come from, "" for all of them."""
    have, of = b["files_coverage"]
    return f" (file trail: {have} of {of} done tasks)" if have < of else ""


def _detail(b: dict[str, Any]) -> list[str]:
    """The indented lines of a full block."""
    out: list[str] = []
    if b["goal"]:  # the stage's own description
        out.append(f"  goal: {b['goal']}")
    if b["spec"]:
        out.append(f"  spec: {b['spec']['title']} ({b['spec']['id']})")
    if b["entries"]:
        out.append("  made: " + _facts(b, b["sessions"]))
    if b["releases"]:
        out.append("  released: " + ", ".join(b["releases"]))
    if b["reason"] and not b["open"]:  # on an open stage it is a pause note
        out.append(f"  ended: {b['reason']}")
    out += _listing("decided", [
        f"{d['id']} {d['owner'] or '-'}: {d['title']}"
        + (f" [{', '.join(_tags(d))}]" if _tags(d) else "") for d in b["decided"]
    ], b["decided_total"], f"rk list --stage {b['id']} --type decision --all")
    out += _listing(
        "replaced", [f"{r['old']} -> {r['new']}" for r in b["replaced"]],
        b["replaced_total"], f"rk show {b['id']}")
    out += _listing("left open", [
        f"{x['id']} {x['title']}" + (" (needs you)" if x["owner"] == "user" else "")
        for x in b["left_open"]
    ], b["left_open_total"], f"rk list --stage {b['id']}")
    if b["files"]:
        shown: list[str] = [
            f"{f['path']} +{f['add']} -{f['del']}" for f in b["files"][:TEXT_MAX]]
        more: int = len(b["files"]) - len(shown) + b["files_more"]
        tail: str = f" (+{more} more files)" if more else ""
        out.append("  files: " + ", ".join(shown) + tail + _trail(b))
    return out


# ---- rows: the strip and the chapters, for text and page ----------------------------


def _date(ts: str, year: str) -> str:
    """`22 Dec`; with its year when that is not `year`."""
    if not _day(ts):
        return "?"
    d: datetime.date = datetime.date.fromisoformat(ts[:10])
    return f"{d.day} {d:%b}" + ("" if ts[:4] == year else f" {d.year}")


def _first(lines: list[str], most: int, more: str) -> list[str]:
    """The first `most` of `lines` and how to see the rest."""
    rest: int = len(lines) - most
    return lines if rest <= 0 else [*lines[:most], f"(+{rest} more: {more})"]


def _strip_rows(told: dict[str, Any], full: bool = False) -> tuple[str, Rows]:
    """(headline, rows) of the strip: the first STRIP_LINES of what it shows by
    default (`full`: all of it), what matters most first (_KINDS), then the newest."""
    st: dict[str, Any] = told["strip"]
    year: str = told["project"]["last"][:4]
    on: dict[str, Any] = st["on"]
    return _strip_head(st, year), [
        ("You were on", [
            f"{on['title']} ({on['id']})" if on
            else "not noted (whoever stops notes it: rk add event TEXT --next TEXT)"]),
        ("Then", _then_lines(st, year, full)),
        ("Next", [st["next"] or "not noted"]),
        ("Needs you", _needs_lines(st, full)),
    ]


def _strip_head(st: dict[str, Any], year: str) -> str:
    """Since when the strip tells what happened."""
    day: str = _date(st["since"], year)
    if not st["known"]:
        return f"The last seven days (since {day}; no earlier visit is known)"
    visit: datetime.datetime | None = _when(st["since"])
    if visit is not None and visit > datetime.datetime.now().astimezone():
        return "Since your last visit (dated ahead of this computer's clock)"
    moment: str = ", ".join(filter(None, (day, st["since"][11:16])))
    return f"Since your last visit ({moment})"


def _then_lines(st: dict[str, Any], year: str, full: bool) -> list[str]:
    """What happened: the numbers, then one line for each change that is shown."""
    # what a release marked stands there once, as the release
    out: set[str] = {x["id"] for x in st["items"] if x["kind"] == "release"}
    order: list[str] = [kind for kind, _, _ in _KINDS]
    shown: list[dict[str, Any]] = sorted(
        (x for x in reversed(st["items"])
         if x["shown"] and (x["kind"] == "release" or x["id"] not in out)),
        key=lambda x: order.index(x["kind"]),
    )
    total: int = st["items_total"]
    counts: str = ", ".join(
        _count(n, one, more) for kind, one, more in _KINDS
        if (n := st["counts"].get(kind, 0))
    ) or "nothing decided, finished or released"
    lines: list[str] = [f"of {_count(total, 'change')}: {counts}" if total else counts]
    first: list[dict[str, Any]] = shown if full else shown[:STRIP_LINES]
    kept: int = len(st["items"])  # the data hold ITEMS_MAX at most
    if kept < total or len(first) < len(shown):
        pool: str = str(kept) if kept < total else "them"
        more_in: str = "" if full else " (more: rk story --full)"
        lines.append(f"{len(first)} of {pool}, what matters first{more_in}:")
    for x in first:  # one line each: _wrapped leaves TEXT_WIDTH - 15 for it
        at: str = f"{_date(x['ts'], year):>6} {x['ts'][11:16]} "
        lines.append(at + textwrap.shorten(
            f"{x['id']} {x['what']}: {x['title']}", TEXT_WIDTH - 15 - len(at),
            placeholder="..."))
    return lines


def _needs_lines(st: dict[str, Any], full: bool) -> list[str]:
    """What waits for the user, and how many questions they put off."""
    needs: list[str] = _first(
        [f"{x['id']} {_cut(x['title'])}: {x['why']}" for x in st["needs"]],
        99 if full else LIST_MAX, "rk list --owner user")
    if st["put_off"]:
        needs.append(
            f"{'and ' if needs else ''}{_count(st['put_off'], 'question')} put off for "
            "later (rk list --type deferred --owner user)")
    return needs or ["nothing"]


def _chapter_head(b: dict[str, Any], year: str) -> str:
    """`12 Dec - 22 Dec, released 0.3.2 to 0.3.8`, `open since 22 Dec`, `planned`."""
    start, end = _date(b["from"], year), _date(b["to"], year)
    span: str = {
        "open": f"open since {start}", "planned": "planned",
        "dropped": f"dropped {end}", "shelved": f"put aside {end}",
    }.get(b["status"], start if start == end else f"{start} - {end}")
    rel: list[str] = b["releases"]  # newest first
    if rel:
        span += f", released {rel[-1]}" + (f" to {rel[0]}" if len(rel) > 1 else "")
    return span


def _chapter_rows(b: dict[str, Any]) -> Rows:
    """The chapter of a stage: why, result, turning points, what is open."""
    c: dict[str, Any] = b["chapter"]
    old: str = ledger.constants.NOT_RECORDED
    neither: bool = c["why"] == c["checked"] == old
    work: list[str] = [_work(c)] if _work(c) else []
    if c["to_do"]:
        work.append(f"{_count(c['to_do'], 'decision')} still to carry out")
    turns: set[str] = {t["id"] for t in c["turns"]}
    dropped: list[str] = [
        f"{x['id']} {_cut(x['title'])}" for x in c["dropped"] if x["id"] not in turns]
    show: str = f"rk list --stage {b['id']}"
    rows: Rows = [
        ("Why, result", [old] if neither else []),
        ("Why", [] if neither else _why_lines(c)),
        ("Result", [] if neither else _result_lines(c)),
        ("Check again", c["again"]),
        ("Corrected", c["corrections"]),
        ("So far" if b["open"] else "Work", ["; ".join(work)] if work else []),
        ("Turns", [
            f"{t['id']} {t['how']}{': ' if t['how'] else ''}{_cut(t['title'])}"
            for t in c["turns"]]),
        ("Dropped", _first(dropped, TEXT_MAX, f"{show} --all")),
        ("Open", [f"{c['open']} ({show})"] if c["open"] else []),
    ]
    return [(label, lines) for label, lines in rows if lines]


def _why_lines(c: dict[str, Any]) -> list[str]:
    """Why the stage was opened, who wrote that down and what it comes from."""
    why: str = c["why"]
    if why and why != ledger.constants.NOT_RECORDED:
        why = {"user": f'"{why}"', "agent": f"{why} (written by the agent)"}.get(
            c["why_by"], f"{why} (written afterwards)")
    if c["why_from"]:
        why += f" ({', '.join(c['why_from'])})"
    return [why] if why else []


def _result_lines(c: dict[str, Any]) -> list[str]:
    """Each sentence of the result with its records and a verdict against it; whether it
    was checked."""
    out: list[str] = [
        r["text"] + (f" ({', '.join(r['ids'])})" if r["ids"] else "")
        + (f" [{r['verdict']}]" if r["verdict"] not in ("", "supported") else "")
        for r in c["result"]
    ]
    if c["checked"] == "yes":
        out.append("checked")
    elif c["checked"]:
        out.append(c["checked"] + (f": {c['unchecked']}" if c["unchecked"] else ""))
    return out


def _work(c: dict[str, Any]) -> str:
    """What of a chapter is finished and how much of it was checked, "" for nothing;
    the viewer says it in the same words (overview.ts)."""
    checked, done = c["proof"]
    none: bool = c["unrecorded"] == done  # every task is from before rk asked
    old: str = f", {c['unrecorded']} without a record" if c["unrecorded"] else ""
    if c["finished"]:
        said: str = f"{_kinds({'task': done, **c['finished']})} finished"
        if not done:
            return said
        return f"{said}, " + (
            f"no check recorded for the task{'' if done == 1 else 's'}" if none
            else f"{checked} of {_count(done, 'task')} checked{old}")
    if not done:
        return ""
    return (f"{_count(done, 'task')} finished, no check recorded" if none
            else f"{checked} of {_count(done, 'finished task')} checked{old}")


def _kinds(n: dict[str, int]) -> str:
    """`4 tasks, 25 debts and 1 deferred entry`, of {type: number}, in this order."""
    types: list[str] = [*(x for x in WORK if x in n), *(x for x in n if x not in WORK)]
    out: list[str] = [
        _count(n[x], x) if x in ("task", "debt")
        else _count(n[x], f"{x} entry", f"{x} entries")
        for x in types if n[x]
    ]
    return " and ".join(filter(None, (", ".join(out[:-1]), out[-1])))


# ---- text: a thread -----------------------------------------------------------------


def render_thread(t: dict[str, Any]) -> list[str]:
    """A thread as text: each decision with its state, under it the work, its
    commits and how we know it worked."""
    out: list[str] = [f"{t['stage'] or 'outside a stage'}, from decision to proof:"]
    out += [
        f"  comes from {o['id']} {o['by'] or '-'}: {_cut(o['title'])}"
        for o in t["origin"]
    ]
    for r in t["rows"]:
        out += [*_reason_lines(r, t["stage"]), *map(_work_line, r["work"])]
    if t["silent"]:
        n: int = len(t["silent"])
        out.append(
            f"  {_count(n, 'decision')} without work that names "
            f"{'it' if n == 1 else 'them'}, and no word on what followed: "
            + _some(t["silent"]))
    if t["rest"]:
        kinds: dict[str, int] = dict(collections.Counter(x["type"] for x in t["rest"]))
        out.append(f"  {_kinds(kinds)} finished, in no line above: {_some(t['rest'])}")
    if t["why"]:
        out.append(f"  commits were not judged: {t['why']}")
    if t["commits"]:
        out.append("  commits without a task:")
    out += [
        f"      {c['short']} {c['date'][:10]} {_cut(c['subject'])}"
        for c in t["commits"]
    ]
    return out + _before_lines(t["rows"])


def _some(rows: list[dict[str, str]]) -> str:
    """The ids of the first SILENT_IDS of `rows` and how many more there are."""
    more: int = len(rows) - SILENT_IDS
    return ", ".join(x["id"] for x in rows[:SILENT_IDS]) + (
        f" +{more}" if more > 0 else "")


def _reason_lines(r: dict[str, Any], stage: str) -> list[str]:
    """The reason of a row in the thread of `stage`, with what is missing."""
    old: str = ledger.constants.NOT_RECORDED
    d: dict[str, Any] = r["decision"]
    marks: list[str] = [g for g in r["gaps"] if g not in (r["state"], "no reason")]
    if r["state"] not in ("", old):  # the last line counts what is from before
        marks.insert(0, r["state"] + (f": {r['then']}" if r["then"] else ""))
    tag: str = f" [{'; '.join(marks)}]" if marks else ""
    if not d:
        return [f"  no reason recorded{tag}:"]
    kind: str = "" if d["type"] == "decision" else f"{d['type']} "
    home: str = f" ({d['stage'] or 'outside a stage'})" if d["stage"] != stage else ""
    out: list[str] = [
        f"  {d['id']} {kind}{d['by'] or '-'}: {_cut(d['title'])}{home}{tag}"]
    if r["because"] not in ("", old):
        out.append(f"      because: {_clip(r['because'], 240)}")
    return out


def _work_line(w: dict[str, Any]) -> str:
    """A piece of work with its commits, its files and how we know it worked."""
    facts: list[str] = [f"through {w['via']}"] if w["via"] else []
    if w["commits"]:
        more: int = len(w["commits"]) - COMMITS_SHOWN
        facts.append("commits " + ", ".join(
            f"{c['short']}{' ' + c['mark'] if c['mark'] else ''}"
            for c in w["commits"][:COMMITS_SHOWN]
        ) + (f" +{more}" if more > 0 else ""))
    if w["files"]:
        facts.append(_count(w["files"], "file"))
    if w["proof"] not in ("", ledger.constants.NOT_RECORDED):
        facts.append(f"check: {w['proof']}")
    return (f"      {w['id']} {w['status']} ({w['by'] or '-'}) {_cut(w['title'])}"
            + (f" [{'; '.join(facts)}]" if facts else ""))


def _before_lines(rows: list[dict[str, Any]]) -> list[str]:
    """One line on what rk did not ask for at the time, none when there is nothing; the
    viewer says it in the same words (overview.ts)."""
    old: str = ledger.constants.NOT_RECORDED
    before: str = ", ".join(
        f"{what} {_count(n, word)}" for what, word, n in (
            ("the reason of", "decision", sum(r["because"] == old for r in rows)),
            ("what followed from", "decision", sum(r["state"] == old for r in rows)),
            ("the check of", "finished task",
             sum(w["proof"] == old for r in rows for w in r["work"])),
        ) if n
    )
    return [f"  {old}: {before}"] if before else []


# ---- text: the whole story ----------------------------------------------------------


def _wrapped(rows: Rows) -> list[str]:
    """`rows` as text: the label, its lines beside it, long ones wrapped."""
    out: list[str] = []
    for label, lines in rows:
        for k, x in enumerate(lines):
            out += textwrap.wrap(
                x, TEXT_WIDTH, initial_indent=f"  {'' if k else label:<13}",
                subsequent_indent=" " * 15, break_long_words=False,
                break_on_hyphens=False,
            )
    return out


def _chapters_text(told: dict[str, Any], full: bool) -> list[str]:
    """The chapters, newest first; beyond TEXT_CHAPTERS only their first line."""
    out: list[str] = []
    for k, b in enumerate(reversed(told["stages"])):
        whole: bool = full or k < TEXT_CHAPTERS
        out.append(f"{b['id']} {b['title']}   "
                   + _chapter_head(b, told["project"]["last"][:4]))
        out += [*_wrapped(_chapter_rows(b)), ""] if whole else []
    return out


def _unstaged_text(u: dict[str, Any]) -> list[str]:
    """What stands outside a stage, and an empty line; nothing for nothing."""
    if not u["entries"]:
        return []
    many: str = _count(u["entries"], "entry", "entries")
    return [
        f"outside a stage: {many}: {_by_type(u)} (rk list --all)",
        *(f"  {x['id']} {x['status']} {x['title']}" for x in u["items"]), "",
    ]


def _releases_line(told: dict[str, Any], everything: bool) -> str:
    """`releases: 0.2.10 2026-12-01 (D-223) | 0.2.9 ... | +2: rk story --all;
    since 0.2.10: 14 done, 9 decisions`; newest first."""
    rel: list[dict[str, Any]] = told["releases"]
    if not rel:
        return "releases: none marked (rk set <ID> --milestone <name>)"
    shown: list[dict[str, Any]] = rel if everything else rel[:RELEASES_SHOWN]
    parts: list[str] = [f"{r['name']} {r['date']} ({r['id']})" for r in shown]
    if len(rel) > len(shown):
        parts.append(f"+{len(rel) - len(shown)}: rk story --all")
    sr: dict[str, Any] = told["since_release"]
    return (f"releases: {' | '.join(parts)}; since {sr['name']}: {sr['done']} done, "
            + _count(sr["decisions"], "decision"))


def _now_text(now: dict[str, Any]) -> list[str]:
    """What is open now: stages, what runs, what waits for the user, what is planned."""
    out: list[str] = ["now:"]
    for s in now["stages"]:
        since: str = f" since {s['since']}" if s["since"] else ""
        who: str = f"claimed by {s['claim8']}{since}" if s["claim"] else "not claimed"
        out.append(f"  {s['id']} {s['title']}: {who}")
        for r in s["running"]:
            out.append(f"    running {r['id']} {r['owner'] or '-'}: {r['title']}")
        if s["running_total"] > len(s["running"]):
            out.append(f"    (+{s['running_total'] - len(s['running'])} more running)")
        for r in s["needs_you"]:
            out.append(f"    needs you {r['id']}: {r['title']}")
    for r in now["other_running"]:
        out.append(f"  running {r['id']} {r['owner'] or '-'}: {r['title']}"
                   f" (stage {r['stage'] or '-'})")
    if now["planned"]:
        out.append("  planned: " + ", ".join(
            f"{x['id']} {x['title']}" for x in now["planned"]))
    return out if len(out) > 1 else [*out, "  nothing open"]


def render_text(
    told: dict[str, Any], full: bool = False,
    threads: list[dict[str, Any]] | None = None,
) -> str:
    """The story as text: the strip, the chapters (newest first), what stands outside
    a stage. `full` adds what is open now, every release and the block of every stage
    (oldest first); a `--stage` query prints the chapter and the block of that one.
    `threads` come last."""
    one: bool = bool(told["query"]["stage"])
    out: list[str] = _chapters_text(told, full)
    if not one:
        head, rows = _strip_rows(told, full)
        p: dict[str, Any] = told["project"]
        out = [
            head, *_wrapped(rows), "", *out, *_unstaged_text(told["unstaged"]),
            _releases_line(told, full),
            f"story: {p['stages']} stages, {p['entries']} entries, "
            f"{p['first'] or '?'} .. {p['last'] or '?'}, {p['active_days']} active "
            f"days, {p['sessions']} sessions",
        ]
        if full:
            out += [*_now_text(told["now"]), ""]
    if full or one:
        for b in told["stages"]:
            out += [first_line(b), *_detail(b)]
    for t in threads or []:
        out += ["", *render_thread(t)]
    if not one:
        out += [
            "",
            "read an entry: rk show <ID>; one stage in full: rk story --stage S-n; "
            "as a page: rk story --format html; rk ui opens on the status page",
        ]
    return "\n".join(out) + "\n"


# ---- html: small parts --------------------------------------------------------------

CSS: str = """
:root{color-scheme:light dark;--fg:#1c1c1c;--bg:#fafaf8;--mute:#6a6a66;--line:#d8d6cf;
--card:#fff;--acc:#2a5db0;--ok:#3a7d44;--warn:#b5651d;--bar:#9db7e0;--pin:#8a4fd0}
@media (prefers-color-scheme:dark){:root{--fg:#e6e6e2;--bg:#161618;--mute:#9a9a94;
--line:#34343a;--card:#1e1e22;--acc:#7aa7ec;--ok:#74c083;--warn:#e0a060;--bar:#3e5c8f;
--pin:#b48af0}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif}
main{max-width:70rem;margin:0 auto;padding:1rem 1.2rem 4rem}
h1{font-size:1.5rem;margin:.4rem 0}h2{font-size:1.15rem;margin:2rem 0 .6rem;
border-bottom:1px solid var(--line);padding-bottom:.2rem}h3{font-size:1rem;
margin:1.4rem 0 .4rem;color:var(--mute)}
code,.id{font:13px ui-monospace,monospace}a.id{color:var(--acc);text-decoration:none}
a.id:hover{text-decoration:underline}.mute{color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:6px;
padding:.6rem .9rem;margin:.6rem 0}
.live{border-left:4px solid var(--ok)}.wait{border-left:4px solid var(--warn)}
details.stage{background:var(--card);border:1px solid var(--line);border-radius:6px;
margin:.5rem 0}details.stage>summary{cursor:pointer;padding:.5rem .8rem;
list-style-position:inside}
details.stage[open]>summary{border-bottom:1px solid var(--line)}
.body{padding:.4rem .9rem .7rem}dl{display:grid;grid-template-columns:7.5rem 1fr;
gap:.2rem .8rem;margin:.3rem 0}dt{color:var(--mute)}dd{margin:0}
ul{margin:.1rem 0;padding-left:1.1rem}li{margin:.1rem 0}
.tag{font-size:12px;color:var(--mute)}.st-done{color:var(--ok)}
.st-open{color:var(--warn)}
.st-planned,.st-dropped,.st-shelved,.st-superseded{color:var(--mute)}
.pin{font-size:11px;font-weight:600;color:#fff;background:var(--pin);
border-radius:3px;padding:0 .35rem}
.rel{font-size:12px;font-weight:600;border:1px solid var(--ok);color:var(--ok);
border-radius:3px;padding:0 .35rem}
.rels{display:flex;flex-wrap:wrap;gap:.5rem;margin:.4rem 0}
.rels .card{margin:0;padding:.3rem .7rem}
.strip{position:relative;margin:.6rem 0;border:1px solid var(--line);border-radius:6px;
background:var(--card);padding:.4rem 0}.row{position:relative;height:16px;margin:2px 0}
.row a{position:absolute;top:0;height:14px;border-radius:3px;background:var(--bar);
font-size:10px;line-height:14px;color:#fff;overflow:hidden;white-space:nowrap;
text-decoration:none;padding:0 3px;min-width:3.4em}.row a.open{background:var(--ok)}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--mute);
padding:0 .4rem}
"""


def _e(text: object) -> str:
    """`text` as it may stand in the page and in an attribute."""
    return html.escape(str(text), quote=True)


def _id(eid: str) -> str:
    """An entry id with the command that shows it: a saved file has no server that a
    link could lead to."""
    t: str = _e(eid)
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _items(
    lst: list[dict[str, Any]], total: int = 0, cmd: str = "", waits: bool = False
) -> str:
    """Entries as a list, "" for none; with `total` how many more there are and the
    command `cmd` that lists them. `waits`: mark those of the user."""
    out: list[str] = []
    for x in lst:
        tags: str = "".join(
            ' <span class="pin">pin</span>' if t == "pin"
            else f' <span class="tag">{_e(t)}</span>'
            for t in _tags(x)
        )
        needs: str = " <b>needs you</b>" if waits and x["owner"] == "user" else ""
        out.append(
            f"<li>{_id(x['id'])} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}{tags}{needs}</li>"
        )
    return (f"<ul>{''.join(out)}</ul>" if out else "") + _more(len(lst), total, cmd)


def _more(shown: int, total: int, cmd: str) -> str:
    """How many of `total` are not shown and the command that lists them."""
    if total <= shown:
        return ""
    return f'<p class="tag">+{total - shown} more: <code>{_e(cmd)}</code></p>'


def _rel(name: str, word: str = "") -> str:
    """The mark of a release."""
    return f'<span class="rel">{word}{_e(name)}</span>'


def _defs(rows: list[tuple[str, str]]) -> str:
    """Labels with their markup beside them: the body of a stage or of the strip."""
    return '<div class="body"><dl>' + "".join(
        f"<dt>{_e(k)}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></div>"


def _fold(name: str, is_open: bool, head: str, body: str) -> str:
    """A stage that folds, with `name` as its anchor."""
    return (f'<details class="stage" id="{_e(name)}"{" open" if is_open else ""}>'
            f"<summary>{head}</summary>{body}</details>")


# ---- html: the block of a stage -----------------------------------------------------


def _head(b: dict[str, Any]) -> str:
    """The first line of a stage, as markup (id, title, window, status, counts)."""
    win: str = f"{_e(b['from'])} .. {_e(b['to'])}" if b["from"] else "no dates"
    claim: str = f", claimed {_e(b['claim8'])}" if b["open"] and b["claim8"] else ""
    rels: str = "".join(" " + _rel(r, "release ") for r in b["releases"])
    counts: str = (
        f" <span class=\"tag\">{b['entries']} entries: {_e(_by_type(b))}</span>"
        if b["entries"] else "")
    return (
        f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
        f"<span class=\"mute\">({win}, <span class=\"st-{_e(b['status'])}\">"
        f"{_e(b['status'])}</span>{claim})</span>{rels}{counts}{_goal_html(b)}"
    )


def _goal_html(b: dict[str, Any]) -> str:
    """Under the stage's head (also when it is folded): `goal` = its own
    description, `spec` = its spec approval with the id; nothing for neither."""
    out: str = ""
    if b["goal"]:
        out += f'<br><span class="goal">goal: {_e(b["goal"])}</span>'
    if b["spec"]:
        out += (f'<br><span class="goal">spec: {_e(b["spec"]["title"])} '
                f'({_id(b["spec"]["id"])})</span>')
    return out


def _body(b: dict[str, Any]) -> str:
    """What a stage shows when it is unfolded."""
    sid: str = b["id"]
    listed: str = f"rk list --stage {sid}"
    rows: list[tuple[str, str]] = []
    if b["entries"]:
        rows.append(("made", _facts(
            b, [f"<code>{_e(s)}</code>" for s in b["sessions"]])))
    if b["releases"]:
        rows.append(("released", " ".join(map(_rel, b["releases"]))))
    if b["reason"] and not b["open"]:
        rows.append(("ended", _e(b["reason"])))
    if b["decided"]:
        rows.append(("decided", _items(
            b["decided"], b["decided_total"], f"{listed} --type decision --all")))
    if b["replaced"]:
        pairs: str = "".join(
            f"<li>{_id(r['old'])} &rarr; {_id(r['new'])}</li>" for r in b["replaced"])
        rows.append(("replaced", f"<ul>{pairs}</ul>" + _more(
            len(b["replaced"]), b["replaced_total"], f"rk show {sid}")))
    if b["left_open"]:
        rows.append(("left open", _items(
            b["left_open"], b["left_open_total"], listed, waits=True)))
    if b["files"]:
        rows.append(("files", _files_html(b)))
    rows.append(("more", f"<code>rk story --stage {_e(sid)}</code> &middot; "
                         f"<code>rk list --stage {_e(sid)} --all</code>"))
    return _defs(rows)


def _files_html(b: dict[str, Any]) -> str:
    """The files that changed most, and how many of the tasks say so."""
    files: str = "".join(
        f"<li><code>{_e(f['path'])}</code> <span class=\"tag\">+{f['add']} "
        f"-{f['del']}</span></li>" for f in b["files"])
    more: str = (
        f'<p class="tag">+{b["files_more"]} more files</p>' if b["files_more"] else "")
    return f"<ul>{files}</ul>{more}{_e(_trail(b))}"


# ---- html: the sections of the page -------------------------------------------------


def _rows_html(rows: Rows) -> str:
    """`rows` as markup, each id in them as `_id` shows one."""

    def line(text: str) -> str:
        """One line of a row."""
        return ledger.constants.ANY_ID_RE.sub(lambda m: _id(m[0]), _e(text))

    return _defs([(label, "<br>".join(map(line, lines))) for label, lines in rows])


def _overview_html(told: dict[str, Any]) -> str:
    """The strip and the chapters, newest first: what `rk story` prints."""
    head, rows = _strip_rows(told)
    year: str = told["project"]["last"][:4]
    chapters: str = "".join(
        _fold(
            f"chapter-{b['id']}", b["open"] or k < HTML_OPEN_CLOSED,
            f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
            f'<span class="mute">{_e(_chapter_head(b, year))}</span>',
            _rows_html(_chapter_rows(b)),
        )
        for k, b in enumerate(reversed(told["stages"]))
    )
    none: str = '<p class="mute">no stage yet</p>'
    return (
        f'<section id="overview"><h2>{_e(head)}</h2><div class="card">'
        f"{_rows_html(rows)}</div></section>"
        '<section id="chapters"><h2>Stages, newest first</h2>'
        f"{chapters or none}</section>"
    )


def _releases_html(told: dict[str, Any]) -> str:
    """The Releases strip: one card per release, newest first, with its date, its
    entry and the stage it belongs to; and what happened since the newest."""
    rel: list[dict[str, Any]] = told["releases"]
    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        f'<div class="card">{_rel(r["name"])} {_e(r["date"])} {_id(r["id"])}'
        + (f' <a class="id" href="#stage-{_e(r["stage"])}">{_e(r["stage"])}</a>'
           if r["stage"] else "")
        + "</div>"
        for r in rel[:HTML_MONTHS]
    )
    more: str = (f'<p class="tag">+{len(rel) - HTML_MONTHS} older: '
                 "<code>rk story --all</code></p>" if len(rel) > HTML_MONTHS else "")
    sr: dict[str, Any] = told["since_release"]
    return (
        f'<section id="releases"><h2>Releases</h2><div class="rels">{cards}</div>'
        f'{more}<p class="mute">Since {_e(sr["name"])}: {_count(sr["done"], "task")} '
        f'done, {_count(sr["decisions"], "decision")}.</p></section>'
    )


def _strip(stages: list[dict[str, Any]], last: str) -> str:
    """Stage bars on one time axis, newest stages (STRIP_STAGES at most)."""
    dated: list[dict[str, Any]] = [b for b in stages if b["from"]][-STRIP_STAGES:]
    if not dated:
        return ""

    def day(iso: str) -> int:
        """The day as a number."""
        return datetime.date.fromisoformat(iso).toordinal()

    first: str = min(b["from"] for b in dated)
    end: str = max([b["to"] or last or b["from"] for b in dated] + [last])
    lo: int = day(first)
    span: int = max(day(end) - lo, 1)
    rows: list[str] = []
    for b in dated:
        at: int = day(b["from"])
        left: float = (at - lo) * 100.0 / span
        width: float = max((day(b["to"] or end) - at) * 100.0 / span, 0.8)
        # DB-137: a short bar keeps CSS min-width (the id fits); `min()` keeps a
        # late one from running past the strip's right end
        rows.append(
            f'<div class="row"><a class="{"open" if b["open"] else "done"}" '
            f'href="#stage-{_e(b["id"])}" '
            f'style="left:min({left:.2f}%,calc(100% - 3.4em));width:{width:.2f}%" '
            f'title="{_e(b["id"])} {_e(b["title"])} {_e(b["from"])} .. '
            f'{_e(b["to"] or "now")}">{_e(b["id"])}</a></div>'
        )
    return (
        f'<div class="strip" aria-label="stages on a time axis">{"".join(rows)}'
        f'<div class="axis"><span>{_e(first)}</span><span>{_e(end)}</span></div></div>'
    )


def _now_html(now: dict[str, Any]) -> str:
    """The now block: open stages, what runs outside them, what is planned."""
    out: list[str] = ['<section id="now"><h2>Now</h2>', *map(_live, now["stages"])]
    if now["other_running"]:
        out.append('<div class="card live"><h3>Running outside an open stage</h3>'
                   + _items(now["other_running"]) + "</div>")
    if not now["stages"] and not now["other_running"]:
        out.append('<p class="mute">no stage is open</p>')
    if now["planned"]:
        out.append('<div class="card"><h3>Planned</h3><ul>' + "".join(
            f"<li>{_id(x['id'])} {_e(x['title'])}</li>"
            for x in now["planned"]) + "</ul></div>")
    return "".join([*out, "</section>"])


def _live(s: dict[str, Any]) -> str:
    """The card of an open stage: who works on it, what runs, what waits for the
    user."""
    listed: str = f"rk list --stage {s['id']}"
    since: str = f" since {_e(s['since'])}" if s["since"] else ""
    who: str = (f"claimed by <code>{_e(s['claim8'])}</code>{since}" if s["claim"]
                else "not claimed by a session")
    out: str = (
        f'<div class="card live" id="stage-{_e(s["id"])}">'
        f"{_id(s['id'])} <b>{_e(s['title'])}</b> "
        f'<span class="mute">{who}</span>{_goal_html(s)}'
    )
    if s["running"]:
        out += "<h3>Running</h3>" + _items(
            s["running"], s["running_total"], f"{listed} --status running")
    else:
        out += '<p class="mute">nothing running</p>'
    if s["needs_you"]:
        out += "<h3>Waiting for you</h3>" + _items(
            s["needs_you"], s["needs_you_total"], f"{listed} --owner user")
    if s["decided"]:
        out += "<h3>Decided (pinned first)</h3>" + _items(
            s["decided"], s["decided_total"], f"{listed} --type decision --all")
    return out + "</div>"


def _month(b: dict[str, Any]) -> str:
    """The month a stage belongs to: that of its end, else of its start."""
    return (b["to"] or b["from"] or b["last"])[:7] or "undated"


def _past_html(stages: list[dict[str, Any]]) -> str:
    """The closed stages by month, newest first; the oldest months one line each."""
    # newest month first, inside a month the later stage first (sorted is stable)
    past: list[dict[str, Any]] = sorted(
        [b for b in stages if not b["open"] and b["status"] != "planned"][::-1],
        key=_month, reverse=True,
    )
    if not past:
        return '<p class="mute">no closed stage yet</p>'
    unfolded: list[str] = [b["id"] for b in past[:HTML_OPEN_CLOSED]]
    out: list[str] = []
    for k, month in enumerate(dict.fromkeys(map(_month, past))):
        group: list[dict[str, Any]] = [b for b in past if _month(b) == month]
        if k < HTML_MONTHS:
            out.append(f"<h3>{_e(month)}</h3>")
            out += [
                _fold(f"stage-{b['id']}", b["id"] in unfolded, _head(b), _body(b))
                for b in group
            ]
            continue
        ids: str = ", ".join(_id(b["id"]) for b in group)
        n: int = sum(b["entries"] for b in group)
        out.append(
            f'<p><b>{_e(month)}</b> {ids} <span class="tag">{n} entries</span></p>')
    return "".join(out)


def _unstaged_html(u: dict[str, Any]) -> str:
    """What stands outside a stage, "" for nothing."""
    if not u["entries"]:
        return ""
    return (f'<p class="mute">Outside a stage: '
            f"{_count(u['entries'], 'entry', 'entries')} ({_e(_by_type(u))}). "
            f"<code>rk list --all</code></p>{_items(u['items'])}")


def render_html(told: dict[str, Any]) -> str:
    """One self-contained page to save: summary, the status (strip and chapters),
    releases, the stages on a time axis, the now block, then the closed stages newest
    first by month; older stages fold, the oldest months to one line. An id is text
    with `rk show <ID>` as its hint."""
    p: dict[str, Any] = told["project"]
    return "".join([
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Project story</title><style>{CSS}</style></head><body><main>",
        "<h1>Project story</h1>",
        '<p class="mute">A saved copy, its ids are plain text. <code>rk ui</code> '
        "opens on the status page, where they are links.</p>",
        f'<p class="mute">{p["stages"]} stages, {p["entries"]} entries, '
        f'{_e(p["first"] or "?")} .. {_e(p["last"] or "?")}, {p["active_days"]} '
        f'active days, {p["sessions"]} sessions. Find any entry with '
        "<code>rk show &lt;ID&gt;</code>.</p>",
        _overview_html(told),
        _releases_html(told),
        _strip(told["stages"], p["last"]),
        _now_html(told["now"]),
        '<section id="past"><h2>Past stages, newest first</h2>',
        _past_html(told["stages"]),
        _unstaged_html(told["unstaged"]),
        "</section></main></body></html>\n",
    ])


# ---- rk story -----------------------------------------------------------------------


def _since(value: str) -> str:
    """The value of --since; refuses what is no day."""
    if value == "":  # the default
        return value
    if not DAY_RE.match(value):
        raise argparse.ArgumentTypeError(f"want YYYY-MM-DD, got {value!r}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a day: {value!r}") from None
    return value


def _options() -> argparse.ArgumentParser:
    """The options of rk story."""
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk story",
        description="How the project evolved, stage by stage, and where it is "
        "now. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    p.add_argument("--stage", default="", metavar="S-n",
                   help="one stage, in full, with the way from its decisions to the "
                   "proof")
    p.add_argument("--since", type=_since, default="", metavar="YYYY-MM-DD",
                   help="only stages open, planned or active since that day")
    p.add_argument("--format", choices=("text", "json", "html"), default="text")
    p.add_argument("--full", "--all", dest="full", action="store_true",
                   help="every stage in full, every release (text)")
    return p


def main(argv: list[str]) -> int:
    """`rk story ...` or `rk trace ...`; `argv[0]` is the command name when rk.py
    passes it (no name: `story`)."""
    if argv and argv[0] in COMMANDS:
        name, *argv = argv
        if name == "trace":
            return story.trace._trace_main(argv)
    a: argparse.Namespace = _options().parse_args(argv)
    try:
        repo: Path = ledger.inputs._repo(a)
        with contextlib.closing(search.index.open_index(repo)) as con:
            visit: str = last_visit(repo, STATE_DIR)
            data: dict[str, Any] = build(
                con, a.stage, a.since, repo, visit, lines_then(repo, STATE_DIR, visit))
            threads: list[dict[str, Any]] = [
                thread(con, repo, b["id"]) for b in data["stages"]
                if a.format == "text" and (a.stage or a.full and b["open"])
            ]
    except core.model.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.stage and not data["stages"]:
        print(f"error: no stage {a.stage}", file=sys.stderr)
        return 1
    search.lookup.note_search(repo, core.model.session_id())
    if a.format == "json":
        print(json.dumps(data))
    elif a.format == "html":
        sys.stdout.write(render_html(data))
    else:
        sys.stdout.write(render_text(data, a.full, threads))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
