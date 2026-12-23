#!/usr/bin/env python3
"""rk story: how a project evolved, stage by stage, and where it is now.

Reads the derived index (rkindex.py: tables entries, events) and builds the strip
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
from types import ModuleType, SimpleNamespace
from typing import Any

COMMANDS: tuple[str, ...] = ("story", "trace")  # the names rk.py hands to main()

CLOSED: tuple[str, ...] = ("done", "dropped", "superseded", "shelved")
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")
DAY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TITLE_MAX: int = 100  # clip of a title in the story (concepts 5: 100, not 80)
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
LINE_KEY: int = 8  # characters that stand for one ledger line in the visit file
# where the viewer keeps its files, and so the user's visits (ui.py, a test compares)
STATE_DIR: Path = Path.home() / ".cache" / "research-kit" / "ui"


# rk.py's loader of a file next to it; rk.py's `_load_sibling` (or ui.py's loader)
# puts it here when it loads this file (DB-199: one copy of the load-by-path code)
LOAD: list[Callable[[str, str], ModuleType]] = []


def _sibling(name: str, file: str) -> ModuleType:
    """`file` next to this one, as module `name`, through the loader in LOAD."""
    if not LOAD:
        raise ImportError(f"story.py needs rk.py's loader for {file}: load it "
                          "with rk._load_sibling()")
    return LOAD[0](name, file)


# ---- build -----------------------------------------------------------------


def _all(con: sqlite3.Connection, sql: str) -> list[dict[str, Any]]:
    """Rows as dicts, whatever the connection's row factory is."""
    cur: sqlite3.Cursor = con.execute(sql)
    names: list[str] = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def _day(ts: str) -> str:
    """`YYYY-MM-DD` of a timestamp or date; '' when it has none."""
    d: str = ts[:10]
    return d if DAY_RE.match(d) else ""


def _minute(ts: str) -> str:
    """`YYYY-MM-DD HH:MM` in local time; the day alone of what has no time."""
    at: datetime.datetime | None = _when(ts) if len(ts) > 10 else None
    return at.astimezone().strftime("%Y-%m-%d %H:%M") if at else _day(ts)


def _num(eid: str) -> int:
    tail: str = eid.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _clip(text: str, width: int = TITLE_MAX) -> str:
    one: str = " ".join(text.split())
    return one if len(one) <= width else one[: width - 3].rstrip() + "..."


def _sentence(text: str) -> str:
    """First sentence of a description, on one line."""
    one: str = " ".join(text.split())
    m: re.Match[str] | None = re.match(r"(.+?[.!?])(\s|$)", one)
    return _clip(m.group(1) if m else one, 160)


CUT_MIN: int = 110  # a shortened title keeps at least this many characters
CUT_MAX: int = 140  # and is cut at a word end before this
FILE_LINES: int = 300  # a file shows only with added and removed lines below this
SPEC_WORD_RE: re.Pattern[str] = re.compile(r"\bspec(s|ification)?\b", re.I)
APPROVED_RE: re.Pattern[str] = re.compile(r"approv", re.I)


def _cut(text: str, keep: int = CUT_MIN, hard: int = CUT_MAX) -> str:
    """`text` as is when short; else cut at the first word end at `keep` or more
    characters (no later than `hard`) and closed with `...`."""
    one: str = " ".join(text.split())
    if len(one) <= keep:
        return one
    at: int = one.find(" ", keep)
    return one[: at if 0 < at <= hard else hard].rstrip() + "..."


def _thin(desc: str) -> bool:
    """A description too short to say what a stage was for (`Stage after S-6.`)."""
    return len(desc.split()) < 5 or len(desc) < 25


def _ref(m: dict[str, Any] | None) -> dict[str, str]:
    return {"id": m["id"], "title": _clip(m["title"], 160)} if m else {}


def _goal(
    s: dict[str, Any], mem: list[dict[str, Any]]
) -> tuple[str, dict[str, str], dict[str, str]]:
    """(goal, spec, first decision). The goal is only ever the stage entry's own
    description, and only when it says something (not `Stage after S-6.`). The
    spec is the stage's first user decision that approves a spec; the first
    decision is its first user decision: data for a reader, not a goal. Each of
    the two is {id, title}, or {} when there is none."""
    desc: str = _sentence(s.get("desc") or "")
    user: list[dict[str, Any]] = [
        m for m in mem if m["type"] == "decision" and m["owner"] == "user"
    ]
    spec: dict[str, Any] | None = next(
        (m for m in user if SPEC_WORD_RE.search(m["title"])
         and APPROVED_RE.search(m["title"])), None)
    return ("" if _thin(desc) else desc), _ref(spec), _ref(user[0] if user else None)


def _home(con: sqlite3.Connection) -> Path:
    """The repo whose ledger the index `con` holds."""
    (path,) = _all(con, "SELECT value FROM meta WHERE key = 'ledger_path'")
    return Path(path["value"]).parents[1]


def _prefixes(con: sqlite3.Connection) -> dict[str, str]:
    """{type: id prefix} of the project, pm/kinds included; rk's own types when a
    file there cannot be read."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        types: dict[str, str] = ledger.known_types(_home(con))
    except (OSError, ValueError, ledger.LedgerError):
        types = ledger.BUILTIN_TYPES
    return types


def _counts(
    ents: list[dict[str, Any]], prefixes: dict[str, str]
) -> dict[str, int]:
    """Entries per type, named by its id prefix (T, D, DB ...): most first, then by
    prefix. Not by the id: `rk set --type` keeps the one of the old type."""
    n: dict[str, int] = {}
    for e in ents:
        pre: str = prefixes.get(e["type"]) or e["id"].rsplit("-", 1)[0]
        n[pre] = n.get(pre, 0) + 1
    return dict(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))


def _brief(e: dict[str, Any]) -> dict[str, Any]:
    """The few fields of an entry that a story line needs."""
    return {
        "id": e["id"], "type": e["type"], "status": e["status"],
        "owner": e["owner"], "title": _clip(e["title"]),
    }


def _releases(
    ents: list[dict[str, Any]],
    events: dict[str, list[dict[str, Any]]],
    rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Releases, newest first, with the `line` and `ts` of their moment and the event
    that marked them (`mark`), and what happened since the newest.

    A release is an entry whose `extra` holds a string `milestone` (its name; set
    with `rk add|set --milestone`). Its date is its `date` field, else the day of
    the event that set the milestone. One record per name, the earliest entry.
    Since the newest: tasks that went done and decisions added on ledger lines
    after the event that marked it."""
    found: dict[str, dict[str, Any]] = {}
    for e in ents:
        name: object = e["extra"].get("milestone")
        if not isinstance(name, str) or not name:
            continue
        marks: list[dict[str, Any]] = [
            v for v in events.get(e["id"], []) if "milestone" in v["keys"].split(",")
        ]
        if not marks:
            continue
        # a milestone is marked after the fact: the entry's own moment is its last
        # status event up to the mark (done; a decision added done: its add)
        settled: list[dict[str, Any]] = [
            v for v in events.get(e["id"], [])
            if v["status"] and v["line"] <= marks[-1]["line"]
        ]
        anchor: dict[str, Any] = settled[-1] if settled else marks[-1]
        date: object = e["extra"].get("date")
        rec: dict[str, Any] = {
            "name": name, "id": e["id"], "line": anchor["line"], "ts": anchor["ts"],
            "date": date if isinstance(date, str) and DAY_RE.match(date)
            else _day(anchor["ts"]),
            "stage": e["id"] if e["type"] == "stage" else e["stage"],
            "mark": marks[-1],
        }
        if name not in found or marks[0]["line"] < found[name]["first"]:
            found[name] = {**rec, "first": marks[0]["line"]}
    ordered: list[dict[str, Any]] = sorted(
        found.values(), key=lambda r: (r["date"], r["line"]), reverse=True
    )
    if not ordered:
        return [], {}
    kind: dict[str, str] = {e["id"]: e["type"] for e in ents}
    at: int = ordered[0]["line"]
    done: int = sum(
        1 for v in rows
        if v["line"] > at and v["status"] == "done" and kind.get(v["id"]) == "task"
    )
    decided: int = sum(
        1 for v in rows
        if v["line"] > at and v["ev"] == "add" and kind.get(v["id"]) == "decision"
    )
    since: dict[str, Any] = {
        "name": ordered[0]["name"], "done": done, "decisions": decided,
    }
    return ordered, since


def build(
    con: sqlite3.Connection, stage: str = "", since: str = "",
    repo: Path | None = None, visit: str = "", had: frozenset[str] | None = None,
) -> dict[str, Any]:
    """The story as JSON-ready data, from an open index (rkindex.open_index).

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
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    rows: list[dict[str, Any]] = _all(
        con,
        "SELECT id, type, title, status, owner, stage, created, updated, "
        "json FROM entries ORDER BY first_line",
    )
    ents: list[dict[str, Any]] = []
    state: dict[str, Any] = {}  # the same entries as the ledger's own functions want
    for r in rows:
        e: dict[str, Any] = json.loads(r["json"])
        state[e["id"]] = ledger.Entry(**e)
        e["pin"] = e["extra"].get("pin") is True  # the ledger field itself
        ents.append(e)
    imported: set[str] = {e["id"] for e in ents if e["extra"].get("imported")}
    cites: dict[str, int] = {}
    for e in ents:
        for dst in set(e["links"]):
            if dst != e["extra"].get("supersedes"):  # a replacement is no vote
                cites[dst] = cites.get(dst, 0) + 1

    events: dict[str, list[dict[str, Any]]] = {}
    sessions: set[str] = set()
    days: set[str] = set()
    ev_rows: list[dict[str, Any]] = _all(
        con, "SELECT line, ts, ev, id, sid, status, keys FROM events ORDER BY line"
    )
    for v in ev_rows:
        events.setdefault(v["id"], []).append(v)
        if v["sid"]:
            sessions.add(v["sid"])
        if not (v["ev"] == "add" and v["id"] in imported):  # carries the import day
            days.add(_day(v["ts"]))
    days.discard("")

    members: dict[str, list[dict[str, Any]]] = {}
    for e in ents:
        if e["type"] != "stage":
            members.setdefault(e["stage"], []).append(e)
    stage_entries: list[dict[str, Any]] = [e for e in ents if e["type"] == "stage"]
    releases, since_release = _releases(ents, events, ev_rows)
    prefixes: dict[str, str] = _prefixes(con)
    all_blocks: list[dict[str, Any]] = [
        _block(
            s, members.get(s["id"], []), events, imported, cites, releases, prefixes
        )
        for s in stage_entries
    ]
    blocks: list[dict[str, Any]] = all_blocks
    if stage:
        blocks = [b for b in blocks if b["id"] == stage]
    if since:
        blocks = [
            b for b in blocks
            if b["status"] == "planned" or b["open"] or b["last"] >= since
        ]
    firsts: list[str] = [
        d for d in (_day(e["created"]) for e in ents) if d
    ]
    log: list[tuple[int, dict[str, object]]] = []
    if repo is not None and any(
        state[s["id"]].extra.get("result_check") for s in stage_entries
    ):
        log = ledger.read_events(repo)
    again: dict[str, list[str]] = {
        s["id"]: ledger.changed_since_check(log, state[s["id"]]) for s in stage_entries
    }
    ended: dict[str, dict[str, Any]] = {v["id"]: v for v in ev_rows if v["status"]}
    rk_events: bool = not ledger.own_event(_home(con))
    for b in blocks:
        mem: list[Any] = [state[m["id"]] for m in members.get(b["id"], [])]
        b["chapter"] = _chapter(
            state, b, mem, releases, ended, again[b["id"]], rk_events)
    return {
        "version": 3,
        "query": {"stage": stage, "since": since},
        "project": {
            "entries": len(ents), "events": len(ev_rows),
            "stages": len(stage_entries),
            "first": min(firsts) if firsts else "",
            "last": max(days) if days else "",
            "active_days": len(days), "sessions": len(sessions),
        },
        "releases": [
            {k: r[k] for k in ("name", "date", "id", "stage")} for r in releases
        ],
        "since_release": since_release,
        "strip": _strip_data(
            state, ev_rows, releases, visit, rk_events, again,
            None if had is None else _new_lines(ev_rows, _home(con), had)),
        "now": _now(stage_entries, members, events, all_blocks),
        "stages": blocks,
        "unstaged": {
            "entries": len(members.get("", [])),
            "by_type": _counts(members.get("", []), prefixes),
            "items": [  # open ones first, newest first
                _brief(e) for e in sorted(
                    members.get("", []),
                    key=lambda e: (e["status"] not in OPEN_STATUSES, -_num(e["id"])),
                )[:LIST_MAX]
            ],
        },
    }


def _block(
    s: dict[str, Any],
    mem: list[dict[str, Any]],
    events: dict[str, list[dict[str, Any]]],
    imported: set[str],
    cites: dict[str, int],
    releases: list[dict[str, Any]],
    prefixes: dict[str, str],
) -> dict[str, Any]:
    """The digest of one stage: window, counts, decisions, what is left."""
    sid: str = s["id"]
    is_imp: bool = sid in imported
    status: str = s["status"]
    own: list[dict[str, Any]] = events.get(sid, [])
    window: list[dict[str, Any]] = list(own)
    for m in mem:
        window += events.get(m["id"], [])
    window = [
        v for v in window if not (v["ev"] == "add" and v["id"] in imported)
    ]
    window_days: list[str] = sorted({_day(v["ts"]) for v in window} - {""})

    start: str = ""
    to: str = ""
    if status != "planned":
        if is_imp:
            start = _day(s["created"])
        else:
            opened: list[str] = [
                _day(v["ts"]) for v in own if v["status"] in ("open", "running")
            ]
            start = (opened[0] if opened else "") or _day(s["created"])
        if status in CLOSED:
            ends: list[str] = [
                _day(v["ts"]) for v in own
                if v["status"] in CLOSED and not (v["ev"] == "add" and is_imp)
            ]
            member_days: list[str] = [_day(m["created"]) for m in mem]
            to = (
                (ends[-1] if ends else "")
                or max([d for d in member_days if d] or [start])
            )
    if to:  # a later change to a closed stage's entry (a replaced decision) is
        # the later stage's activity, not this one's
        window = [v for v in window if _day(v["ts"]) <= to]
        window_days = sorted({_day(v["ts"]) for v in window} - {""})
    reopened: int = 0
    closed_seen: bool = False
    for v in own:
        if v["status"] in CLOSED:
            closed_seen = True
        elif v["status"] == "open" and closed_seen:
            reopened += 1
            closed_seen = False

    done_tasks: list[dict[str, Any]] = [
        m for m in mem if m["type"] == "task" and m["status"] == "done"
    ]
    tasks: list[dict[str, Any]] = [m for m in mem if m["type"] == "task"]
    changed: dict[str, dict[str, int]] = {}
    for m in mem:
        for f in m.get("files") or []:
            c: dict[str, int] = changed.setdefault(
                f["path"], {"add": 0, "del": 0}
            )
            c["add"] += max(f["add"], 0)  # -1 is a binary file: no lines
            c["del"] += max(f["del"], 0)
    # only a file that gained and lost lines, both under FILE_LINES, tells a human
    # something: a new file of thousands of lines does not
    top_files: list[dict[str, Any]] = [
        {"path": p, **c}
        for p, c in sorted(
            changed.items(), key=lambda kv: (-(kv[1]["add"] + kv[1]["del"]), kv[0])
        )
        if 0 < c["add"] < FILE_LINES and 0 < c["del"] < FILE_LINES
    ]
    goal, spec, first_decision = _goal(s, mem)

    decisions: list[dict[str, Any]] = sorted(
        [m for m in mem if m["type"] == "decision"],
        key=lambda m: (-int(m["pin"]), -cites.get(m["id"], 0), -_num(m["id"])),
    )
    replaced: list[dict[str, Any]] = [
        {"old": m["extra"]["supersedes"], "new": m["id"]}
        for m in mem if isinstance(m["extra"].get("supersedes"), str)
    ]
    left: list[dict[str, Any]] = sorted(
        [m for m in mem if m["status"] in OPEN_STATUSES],
        key=lambda m: (m["owner"] != "user", -_num(m["id"])),
    )
    tok: Callable[[str], str] = _sibling("rk_ledger", "ledger.py").sid_token  # D-497
    sess: list[str] = sorted({tok(v["sid"]) for v in window if v["sid"]})
    claim: str = str(s.get("claim") or "")
    return {
        "id": sid, "title": s["title"], "status": status,
        "open": status == "open",
        "from": start, "to": to,
        "last": window_days[-1] if window_days else (to or start),
        "claim": claim, "claim8": tok(claim),
        "entries": len(mem),
        "by_type": _counts(mem, prefixes),
        "active_days": len(window_days),
        "sessions": sess,
        "reopened": reopened,
        "goal": goal, "spec": spec, "first_decision": first_decision,
        "reason": _clip(str(s["extra"].get("reason", ""))),
        "releases": [r["name"] for r in releases if r["stage"] == sid],
        "made": {
            "done": sum(1 for t in tasks if t["status"] == "done"),
            # dropped, superseded, shelved: closed without being done
            "dropped": sum(
                1 for t in tasks
                if t["status"] not in OPEN_STATUSES and t["status"] != "done"
            ),
            "open": sum(1 for t in tasks if t["status"] in OPEN_STATUSES),
        },
        "decided": [
            {
                **_brief(m), "title": _clip(m["title"], 160),  # the whole title
                "cites": cites.get(m["id"], 0), "pin": m["pin"],
                "replaced_by": str(m["extra"].get("superseded_by", "")),
            }
            for m in decisions[:LIST_MAX]
        ],
        "decided_total": len(decisions),
        "replaced": replaced[:LIST_MAX],
        "replaced_total": len(replaced),
        "left_open": [_brief(m) for m in left[:LIST_MAX]],
        "left_open_total": len(left),
        "files": top_files[:LIST_MAX],
        "files_more": max(len(top_files) - LIST_MAX, 0),
        "files_coverage": [
            sum(1 for t in done_tasks if t.get("files")), len(done_tasks)
        ],
    }


def _now(
    stages: list[dict[str, Any]],
    members: dict[str, list[dict[str, Any]]],
    events: dict[str, list[dict[str, Any]]],
    blocks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Open stages with who claims them, what runs, what waits for the user and
    their decisions (pinned first); planned stages; running entries that belong
    to no open stage."""
    open_ids: set[str] = {s["id"] for s in stages if s["status"] == "open"}
    digest: dict[str, dict[str, Any]] = {b["id"]: b for b in blocks}
    out: list[dict[str, Any]] = []
    for s in stages:
        if s["id"] not in open_ids:
            continue
        mem: list[dict[str, Any]] = members.get(s["id"], [])
        running: list[dict[str, Any]] = [
            {**_brief(m), "started": _day(str(m.get("started") or ""))}
            for m in mem if m["status"] == "running"
        ]
        waits: list[dict[str, Any]] = [
            _brief(m) for m in mem
            if m["status"] in ("open", "staged") and m["owner"] == "user"
            and m["type"] != "decision"
        ]
        claims: list[dict[str, Any]] = [
            v for v in events.get(s["id"], []) if v["ev"] == "claim"
        ]
        claim: str = str(s.get("claim") or "")
        out.append({
            "id": s["id"], "title": s["title"], "claim": claim,
            "claim8": _sibling("rk_ledger", "ledger.py").sid_token(claim),  # D-497
            "since": _day(claims[-1]["ts"]) if claim and claims else "",
            "running": running[:RUNNING_MAX], "running_total": len(running),
            "needs_you": waits[:LIST_MAX], "needs_you_total": len(waits),
            "goal": digest[s["id"]]["goal"], "spec": digest[s["id"]]["spec"],
            "decided": digest[s["id"]]["decided"][:TEXT_MAX],
            "decided_total": digest[s["id"]]["decided_total"],
        })
    loose: list[dict[str, Any]] = [
        {**_brief(m), "stage": k}
        for k, ms in members.items() if k not in open_ids
        for m in ms if m["status"] == "running"
    ]
    return {
        "stages": out,
        "planned": [
            {"id": s["id"], "title": s["title"]}
            for s in stages if s["status"] == "planned"
        ],
        "other_running": loose[:RUNNING_MAX],
        "other_running_total": len(loose),
    }


# ---- the overview: strip and chapters (D-637) ------------------------------


def visit_name(repo: Path) -> str:
    """The file in STATE_DIR with the user's visits to the overview of `repo`."""
    key: str = hashlib.sha256(os.fsencode(repo.resolve())).hexdigest()
    return f"visit-{key[:16]}.json"


def _when(ts: str) -> datetime.datetime | None:
    at: datetime.datetime | None = _sibling("rk_trail", "trail.py")._when(ts)
    return at


def visit_over(d: dict[str, Any], now: datetime.datetime) -> bool:
    """Whether the newest visit (`last`) of the visit file `d` has ended: a reload or a
    page left open belongs to it. One in the future: the clock was wrong then, its
    lines (`had`) are right."""
    last: datetime.datetime | None = _when(d["last"])
    return last is not None and (now - last > VISIT_GAP or (
        last - now > VISIT_GAP and d["last"] in d.get("had", {})))


def last_visit(repo: Path, folder: Path) -> str:
    """When the user last looked at the overview, from the file that the viewer writes
    into `folder`: the newest visit, or the one before it while that one goes on; ""
    when it is not known."""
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


def _keyed(repo: Path) -> list[tuple[str, bytes]]:
    """Each line of the ledger with its short hash, in the order of the file."""
    raw: bytes = (repo / _sibling("rk_ledger", "ledger.py").LEDGER_REL).read_bytes()
    size: int = LINE_KEY // 4 * 3  # base64: four characters for three bytes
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
    if type(n) is not int or not isinstance(text, str) or not (
        0 <= n * LINE_KEY <= len(text)
    ):
        return None
    return frozenset(text[k:k + LINE_KEY] for k in range(0, n * LINE_KEY, LINE_KEY))


def _happened(e: Any, v: dict[str, Any], was: str, events: bool) -> tuple[str, str]:
    """(kind, what) of ledger line `v`, which gives entry `e` a status; `was`: the one
    before. `events`: rk's own events exist here (`own_event`)."""
    now: str = v["status"]
    what: str = {
        "open": "added" if v["ev"] == "add" else "reopened" if was in CLOSED
        else "back to open",
        "running": "started", "done": "finished", "shelved": "put aside",
    }.get(now, now)
    if e.type == "decision":
        if now == "superseded":
            what = f"replaced by {e.extra.get('superseded_by', '?')}"
        return "decision", "decided" if now == "done" else what
    if e.type == "stage" and now != "planned":
        fresh: bool = now == "open" and was not in CLOSED
        return "stage", "opened" if fresh else "closed" if now == "done" else what
    if e.type == "event" and events:
        return "event", "happened" if now == "done" else what
    if e.type in WORK and now in CLOSED:
        return "done" if now == "done" else "dropped", what
    return "other", what


def _strip_data(
    state: dict[str, Any], rows: list[dict[str, Any]], releases: list[dict[str, Any]],
    visit: str, events: bool, again: dict[str, list[str]],
    new: set[int] | None = None,
) -> dict[str, Any]:
    """What happened since `visit` (not known: since the start of the day seven days
    ago), what we were on, the next step, and what waits for the user. `new`: the
    lines that were not here then (`_new_lines`); they count whatever their date, since
    those of a second computer come later. Without it the time decides, and a visit
    dated ahead of the clock is none."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    now: datetime.datetime = datetime.datetime.now().astimezone()
    then: datetime.datetime | None = _when(visit)
    ahead: bool = then is not None and then > now
    known: bool = then is not None and not (ahead and new is None)
    week: datetime.datetime = now - datetime.timedelta(days=VISIT_DAYS)
    since: str = visit if known else week.replace(
        hour=0, minute=0, second=0, microsecond=0
    ).isoformat()
    start: datetime.datetime = _when(since) or week
    found: dict[tuple[str, str], tuple[datetime.datetime, int, dict[str, Any]]] = {}

    def put(e: Any, kind: str, what: str, v: dict[str, Any]) -> None:
        at: datetime.datetime | None = _when(v["ts"])
        if at is None:
            return
        older: bool = at < start
        if known and new is not None:
            if v["line"] not in new:
                return
            what += ", arrived since" if older and not ahead else ""
        elif older:
            return
        pin: bool = e.extra.get("pin") is True
        found[e.id, kind] = (at, v["line"], {
            "ts": v["ts"], "kind": kind, "what": what, "id": e.id,
            "title": _clip(e.title, 160), "stage": e.stage,
            "shown": kind != "other" and (kind != "event" or pin),
        })

    was: dict[str, str] = {}
    for v in rows:
        e: Any = state[v["id"]]
        # the line of an imported entry carries the day of the import
        if v["status"] and not (v["ev"] == "add" and e.extra.get("imported")):
            for end in ("done", "dropped"):  # open again: it did not end
                found.pop((e.id, end), None)
            put(e, *_happened(e, v, was.get(e.id, ""), events), v)
        was[e.id] = v["status"] or was.get(e.id, "")
    for (eid, kind) in [k for k in found if k[1] == "event"]:
        if state[eid].status == "dropped":  # logged by mistake
            del found[eid, kind]
    for r in releases:  # it happened when it was marked, not when it was decided
        if not (r["mark"]["ev"] == "add" and state[r["id"]].extra.get("imported")):
            put(state[r["id"]], "release", f"released {r['name']}", r["mark"])
    items: list[dict[str, Any]] = [
        x for _, _, x in sorted(found.values(), key=lambda f: f[:2])
    ]
    # the places go to what is shown by default, by kind, then to the newest: starts
    # push out no release, and events nobody marked no finished work
    order: list[str] = [*(kind for kind, _, _ in _KINDS), "other"]
    keep: list[int] = sorted(
        range(len(items)),
        key=lambda k: (not items[k]["shown"], order.index(items[k]["kind"]), -k),
    )[:ITEMS_MAX]
    notes: list[Any] = [
        e for e in state.values() if events and e.type == "event"
        and e.status != "dropped" and e.extra.get("next")
    ]
    on: Any = max(
        notes, key=lambda e: (_when(e.created) or start, e.lines[0]), default=None
    )
    return {
        "since": since, "known": known,
        "on": {} if on is None else {
            "id": on.id, "title": on.title, "stage": on.stage, "ts": on.created},
        "next": "" if on is None else str(on.extra["next"]),
        "items": [items[k] for k in sorted(keep)], "items_total": len(items),
        "counts": dict(collections.Counter(x["kind"] for x in items)),
        "needs": _needs(state, again),
        "put_off": sum(  # the user's questions for later: no need now, but there
            e.owner == "user" and e.type == "deferred"
            and ledger.shown_status(state, e) in OPEN_STATUSES for e in state.values()),
    }


def _needs(state: dict[str, Any], again: dict[str, list[str]]) -> list[dict[str, str]]:
    """What waits for the user: their open entries, but none put aside on purpose;
    then the open stages that only lack the sign-off."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    mine: list[tuple[Any, str]] = [
        (e, f"{e.type} for you, {e.status}") for e in state.values()
        if e.owner == "user" and e.type not in ("deferred", "stage")
        and ledger.shown_status(state, e) in OPEN_STATUSES
    ] + [
        (e, "its result is checked and waits for your sign-off")
        for e in state.values() if e.type == "stage" and e.status == "open"
        and not ledger.result_gap(e) and not again[e.id]
    ]
    return [
        {"id": e.id, "title": _clip(e.title, 160), "stage": e.stage, "why": why}
        for e, why in mine
    ]


def _finished(e: Any, events: bool) -> bool:
    """`e` is work that ended finished: no decision, no stage and none of rk's own
    events (`events`: they exist here), which are `done` from the start."""
    return e.status == "done" and e.type not in ("decision", "stage") and not (
        events and e.type == "event")


def _chapter(
    state: dict[str, Any], b: dict[str, Any], mem: list[Any],
    releases: list[dict[str, Any]], ended: dict[str, dict[str, Any]],
    again: list[str], events: bool,
) -> dict[str, Any]:
    """Why stage `b` was opened, its result, its turning points and what is left.
    `mem`: its entries; `ended`: the event with the last status of each entry;
    `events`: rk's own events exist here (`own_event`)."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    s: Any = state[b["id"]]
    f: dict[str, str] = ledger.stage_texts(s)
    result: list[dict[str, Any]] = [
        {"text": text, "ids": ids, "verdict": v} for text, ids, v in ledger.sentences(s)
    ]
    checked: str = ""
    if s.status in ("dropped", "shelved"):  # it has a reason instead of a result
        why: str = str(s.extra.get("reason", ""))
        result = [{"text": why, "ids": [], "verdict": ""}] if why else []
    elif f.get("result") == ledger.NOT_RECORDED:
        checked = ledger.NOT_RECORDED
    elif result or s.status == "done":
        checked = "not checked" if ledger.result_gap(s) else "yes"

    names: dict[str, str] = {r["id"]: r["name"] for r in releases if r["stage"] == s.id}

    def how(e: Any) -> str:
        if e.id in names:
            return f"released {names[e.id]}"
        if e.type == "decision" and e.status == "superseded":
            return f"replaced by {e.extra.get('superseded_by', '?')}"
        if e.status in ("dropped", "superseded", "shelved"):
            return "put aside" if e.status == "shelved" else "dropped"
        return "pinned" if e.extra.get("pin") is True else ""

    def at(e: Any) -> tuple[datetime.datetime, int]:
        """When `e` got its present status; the time counts, not the place in the
        file: the lines of a second computer come later."""
        v: dict[str, Any] = ended.get(e.id, {"ts": "", "line": 0})
        never: datetime.datetime = datetime.datetime.min.replace(
            tzinfo=datetime.timezone.utc)
        return _when(v["ts"]) or never, v["line"]

    def turned(e: Any) -> bool:
        if e.id in names:
            return True
        if e.type != "task" and (e.type != "decision" or e.status == "dropped"):
            return False
        late: bool = (  # it ended after its stage did: no turn of that stage
            s.status in CLOSED and e.status in CLOSED and e.status != "done"
            and ended.get(e.id, {}).get("ev") != "add" and at(e) > at(s)
        )
        return bool(how(e)) and not late

    turns: list[Any] = [
        state[i] for i in f.get("turns", "").split(", ") if i in state
    ]
    picked: bool = bool(turns)
    if not picked:
        turns = sorted(filter(turned, [s, *mem]), key=at)[-ledger.TURNS_MAX:]
    proofs: list[str] = [
        ledger.proof(e) for e in mem if e.type == "task" and e.status == "done"
    ]
    old: int = proofs.count(ledger.NOT_RECORDED)
    return {
        "why": f.get("why", ""), "why_by": f.get("why_by", ""),
        "why_from": [i for i in f.get("why_from", "").split(", ") if i],
        "result": result, "checked": checked, "unchecked": f.get("unchecked", ""),
        "again": again,
        "turns": [{**_ref({"id": e.id, "title": e.title}), "how": how(e)}
                  for e in turns],
        "turns_picked": picked,
        "dropped": [
            _ref({"id": e.id, "title": e.title}) for e in mem
            if e.type in WORK and e.status in ("dropped", "shelved", "superseded")
        ],
        "open": b["left_open_total"],
        "to_do": sum(
            1 for e in mem if e.type == "decision" and e.status == "done"
            and ledger.decision_state(state, e) == "to do"
        ),
        "proof": [
            len(proofs) - old - proofs.count(ledger.NOT_CHECKED), len(proofs)
        ],
        "unrecorded": old,
        "finished": dict(collections.Counter(  # beside the tasks, by type
            e.type for e in mem if e.type != "task" and _finished(e, events))),
        "corrections": f.get("corrections", "").splitlines(),
    }


# ---- thread: from the decisions of a stage to the proof (D-637) -------------


def _reasons(
    state: dict[str, Any], events: bool
) -> Callable[[Any], tuple[str, str]]:
    """What gives the reason of a piece of work: (id, the linked task it comes
    through or ""), ("", "") for none. As `trail.gaps` counts one: a decision that
    names the work or that it links, a debt or an event at either end of a link, else
    the reason of a task it links; the first in ledger order."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    rank: dict[str, int] = {i: k for k, i in enumerate(state)}
    named: dict[str, str] = {}  # work -> the decision that says it follows
    linked: dict[str, str] = {}  # work -> the debt or event that links it
    other: set[str] = {
        e.id for e in state.values() if e.type == "debt"
        or (e.type == "event" and events and e.status != "dropped")
    }
    for e in state.values():
        if e.type == "decision":
            for i in ledger.then_ids(e):
                named.setdefault(i, e.id)
        elif e.id in other:
            for i in e.links:
                linked.setdefault(i, e.id)

    def links(e: Any) -> list[str]:
        return sorted((i for i in e.links if i in rank), key=lambda i: rank[i])

    def own(e: Any) -> str:
        mine: list[str] = links(e)
        return (
            named.get(e.id)
            or next((i for i in mine if state[i].type == "decision"), "")
            or next((i for i in mine if i in other), "")
            or linked.get(e.id, "")
        )

    def reason(e: Any) -> tuple[str, str]:
        seen: set[str] = set()
        todo: list[tuple[str, str]] = [(e.id, "")]
        for i, via in todo:  # grows while it is walked: the nearest reason first
            if i in seen:
                continue
            seen.add(i)
            if own(state[i]):
                return own(state[i]), via
            todo += [
                (x, via or x) for x in links(state[i]) if state[x].type == "task"
            ]
        return "", ""

    return reason


def thread(con: sqlite3.Connection, repo: Path, sid: str) -> dict[str, Any]:
    """The way from the decisions of stage `sid` to the work, its commits and how we
    know it worked; `sid` "": what stands outside a stage. Asks git. KeyError for an
    id that is no stage."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    trail: ModuleType = _sibling("rk_trail", "trail.py")
    state: dict[str, Any] = {
        r["id"]: ledger.Entry(**json.loads(r["json"]))
        for r in _all(con, "SELECT id, json FROM entries ORDER BY first_line")
    }
    if sid and (sid not in state or state[sid].type != "stage"):
        raise KeyError(sid)
    lacks: dict[str, Any] = trail.gaps(repo, state, True, sid)
    bare: set[str] = {x["id"] for x in lacks["no_reason"]}
    events: bool = not ledger.own_event(repo)
    git: dict[str, Any] | None = trail.places(repo)  # None: it could not be asked
    full: dict[str, list[str]] = {}  # the hashes in it by their first four digits
    for h in git or {}:
        full.setdefault(h[:4], []).append(h)

    def commit(h: str, eid: str) -> dict[str, str]:
        """Commit `h` of entry `eid`, with a mark unless it is on the base branch or
        on the entry's own one."""
        at: str = next((x for x in full.get(h[:4], []) if x.startswith(h)), "")
        if git is None or not at:
            return _commit(h, mark="" if git is None else "not in git now")
        c, on = git[at]
        off: str = "" if on & {"", eid} else f"not on {lacks['base']}"
        return _commit(c.short, c.date, c.subject, off)

    now: dict[str, list[str]] = {}
    for c in reversed(trail.commits(repo, state, older=True)):  # oldest first
        for i in c.tasks:
            now.setdefault(i, []).append(c.hash)

    def commits(w: Any) -> list[dict[str, str]]:
        """Those that name `w`, then the recorded ones git has elsewhere. One that is
        in no branch any more only when there is no other: a rebase replaced it."""
        have: list[str] = now.get(w.id, [])
        more: list[dict[str, str]] = [
            commit(h, w.id) for h in w.commits if not any(x.startswith(h) for x in have)
        ]
        return [commit(h, w.id) for h in have] + [
            c for c in more if c["date"] or not have
        ]

    mine: list[Any] = [
        e for e in state.values() if e.stage == sid and e.type != "stage"
    ]
    decided: list[Any] = [e for e in mine if e.type == "decision"]
    rows: dict[str, list[dict[str, Any]]] = {
        e.id: [] for e in decided if e.extra.get("then")
    }
    work: list[str] = [e.id for e in mine if e.type == "task"]
    for d in decided:  # what follows from it elsewhere stands here too
        work += [i for i in ledger.then_ids(d) if i in state]
    reason: Callable[[Any], tuple[str, str]] = _reasons(state, events)
    for w in (state[i] for i in dict.fromkeys(work)):
        because, via = reason(w)
        rows.setdefault(because, []).append({
            "id": w.id, "title": _clip(w.title, 160),
            "status": ledger.shown_status(state, w), "by": w.owner,
            "commits": commits(w),
            "files": len({x["path"] for x in w.files}),
            "proof": ledger.proof(w), "via": via,
        })
    order: dict[str, int] = {i: k for k, i in enumerate([*state, ""])}
    # outside a stage commits are asked for their task from the hook on, as rk trail
    judged: dict[str, Any] = lacks if sid else trail.gaps(repo, state)
    return {
        "stage": sid, "why": judged["why"],  # why no commits were judged, or ""
        "origin": [
            {"id": i, "title": _clip(state[i].title, 160), "by": state[i].owner}
            for i in (str(state[sid].extra.get("why_from", "")) if sid else "").split(
                ", ") if i in state
        ],
        "rows": [
            _row(state, i, rows[i], bare) for i in sorted(rows, key=lambda i: order[i])
        ],
        "silent": [
            _ref({"id": e.id, "title": e.title}) for e in decided
            if e.id not in rows and e.status != "dropped"
        ],
        "rest": [  # finished and in no row, as a debt repaired on the way
            {**_ref({"id": e.id, "title": e.title}), "type": e.type} for e in mine
            if _finished(e, events) and e.id not in rows and e.id not in work
        ],
        "commits": [] if sid else [
            _commit(c["short"], c["date"], c["subject"]) for c in judged["gaps"]
        ],
    }


def _commit(
    short: str, date: str = "", subject: str = "", mark: str = ""
) -> dict[str, str]:
    return {"short": short, "date": date, "subject": subject, "mark": mark}


def _row(
    state: dict[str, Any], did: str, work: list[dict[str, Any]], bare: set[str]
) -> dict[str, Any]:
    """One row of a thread: the reason `did` ("": none), what became of it, its work
    and what is missing. `bare`: the tasks without a reason."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    out: dict[str, Any] = {
        "decision": {}, "because": "", "then": "", "state": "", "work": work,
        "gaps": [],
    }
    if did:
        d: Any = state[did]
        out["decision"] = {
            "id": did, "title": _clip(d.title, 160), "type": d.type, "by": d.owner,
            "stage": d.stage,
        }
        if d.type == "decision":
            then: str = str(d.extra.get("then", ""))
            out["because"] = str(d.extra.get("because") or ledger.NOT_RECORDED)
            if not ledger.then_ids(d):
                out["then"] = then.partition(":")[2].strip()
            out["state"] = ledger.decision_state(state, d)
            if d.status == "superseded":
                out["state"] = f"replaced by {d.extra.get('superseded_by', '?')}"
            elif d.status != "done":
                out["state"] = d.status
            if out["state"] in ("to do", "partly dropped"):
                out["gaps"].append(out["state"])
        elif d.type != "event":
            out["state"] = ledger.shown_status(state, d)
    if any(
        w["proof"] == ledger.NOT_CHECKED and state[w["id"]].type == "task" for w in work
    ):
        out["gaps"].append("not checked")
    if not did and any(w["id"] in bare for w in work):
        out["gaps"].append("no reason")
    return out


# ---- text ------------------------------------------------------------------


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
        kinds: str = ", ".join(f"{n} {p}" for p, n in b["by_type"].items())
        line += f" {b['entries']} entries: {kinds}"
    return line


def _tags(d: dict[str, Any]) -> list[str]:
    """Why a decision is listed: `pin`, `<n> cites`, `replaced by D-n`."""
    tags: list[str] = []
    if d.get("pin"):
        tags.append("pin")
    if d.get("cites"):
        tags.append(f"{d['cites']} cite" + ("" if d["cites"] == 1 else "s"))
    if d.get("replaced_by"):
        tags.append(f"replaced by {d['replaced_by']}")
    return tags


def _tag(d: dict[str, Any]) -> str:
    tags: list[str] = _tags(d)
    return f" [{', '.join(tags)}]" if tags else ""


def _listing(label: str, items: list[str], total: int, more: str) -> list[str]:
    """`  label: first` then the rest aligned under it; a last cut-off note."""
    if not items:
        return []
    pad: str = " " * (len(label) + 4)
    out: list[str] = [f"  {label}: {items[0]}"] + [pad + x for x in items[1:]]
    if total > len(items):
        out.append(f"{pad}(+{total - len(items)} more: {more})")
    return out


def _goal_line(b: dict[str, Any]) -> list[str]:
    """`  goal: <the stage's own description>` and `  spec: <title> (D-n)` for its
    spec approval; a stage with neither gets no such line."""
    out: list[str] = [f"  goal: {b['goal']}"] if b["goal"] else []
    if b["spec"]:
        out.append(f"  spec: {b['spec']['title']} ({b['spec']['id']})")
    return out


def _detail(b: dict[str, Any]) -> list[str]:
    """The indented lines of a full block."""
    sid: str = b["id"]
    out: list[str] = _goal_line(b)
    if b["entries"]:
        m: dict[str, int] = b["made"]
        facts: list[str] = [
            f"tasks {m['done']} done, {m['dropped']} dropped, {m['open']} open",
            f"{b['active_days']} active days",
        ]
        if b["sessions"]:
            facts.append("sessions " + " ".join(b["sessions"]))
        if b["reopened"]:
            facts.append(f"reopened {b['reopened']}x")
        out.append("  made: " + "; ".join(facts))
    if b["releases"]:
        out.append("  released: " + ", ".join(b["releases"]))
    if b["reason"] and not b["open"]:  # on an open stage it is a pause note
        out.append(f"  ended: {b['reason']}")
    out += _listing(
        "decided",
        [
            f"{d['id']} {d['owner'] or '-'}: {d['title']}{_tag(d)}"
            for d in b["decided"][:TEXT_MAX]
        ],
        b["decided_total"],
        f"rk list --stage {sid} --type decision --all",
    )
    out += _listing(
        "replaced",
        [f"{r['old']} -> {r['new']}" for r in b["replaced"][:TEXT_MAX]],
        b["replaced_total"],
        f"rk show {sid}",
    )
    out += _listing(
        "left open",
        [
            f"{x['id']} {x['title']}" + (" (needs you)" if x["owner"] == "user" else "")
            for x in b["left_open"][:TEXT_MAX]
        ],
        b["left_open_total"],
        f"rk list --stage {sid}",
    )
    if b["files"]:
        have, of = b["files_coverage"]
        shown: list[str] = [
            f"{f['path']} +{f['add']} -{f['del']}" for f in b["files"][:TEXT_MAX]
        ]
        more: int = len(b["files"]) - len(shown) + b["files_more"]
        tail: str = f" (+{more} more files)" if more else ""
        trail: str = f" (file trail: {have} of {of} done tasks)" if have < of else ""
        out.append("  files: " + ", ".join(shown) + tail + trail)
    return out


Rows = list[tuple[str, list[str]]]  # what text and page print: a label, its lines
_KINDS: tuple[tuple[str, str, str], ...] = (  # of the strip: what matters first
    ("release", "release", "releases"),  # kind, the words for one and for more
    ("stage", "stage opened or closed", "stages opened or closed"),
    ("decision", "decision", "decisions"), ("event", "event noted", "events noted"),
    ("dropped", "dropped or put aside", "dropped or put aside"),
    ("done", "finished", "finished"),
)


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


def _strip_rows(story: dict[str, Any], full: bool = False) -> tuple[str, Rows]:
    """(headline, rows) of the strip: the first STRIP_LINES of what it shows by
    default (`full`: all of it), what matters most first (_KINDS), then the newest."""
    st: dict[str, Any] = story["strip"]
    year: str = story["project"]["last"][:4]
    day: str = _date(st["since"], year)
    visit: datetime.datetime | None = _when(st["since"])
    ahead: bool = visit is not None and visit > datetime.datetime.now().astimezone()
    moment: str = "dated ahead of this computer's clock" if ahead else ", ".join(
        filter(None, (day, st["since"][11:16])))
    head: str = (
        f"Since your last visit ({moment})" if st["known"]
        else f"The last seven days (since {day}; no earlier visit is known)"
    )
    shown: list[dict[str, Any]] = [x for x in st["items"] if x["shown"]]
    out: set[str] = {x["id"] for x in shown if x["kind"] == "release"}
    shown = [x for x in shown if x["kind"] == "release" or x["id"] not in out]
    order: list[str] = [kind for kind, _, _ in _KINDS]
    shown = sorted(shown[::-1], key=lambda x: order.index(x["kind"]))
    total: int = st["items_total"]
    counts: str = ", ".join(
        f"{n} {one if n == 1 else more}" for kind, one, more in _KINDS
        if (n := st["counts"].get(kind, 0))
    ) or "nothing decided, finished or released"
    then: list[str] = [f"of {_count(total, 'change')}: {counts}" if total else counts]
    first: list[dict[str, Any]] = shown if full else shown[:STRIP_LINES]
    kept: int = len(st["items"])  # the data hold ITEMS_MAX at most
    if kept < total or len(first) < len(shown):
        pool: str = str(kept) if kept < total else "them"
        more_in: str = "" if full else " (more: rk story --full)"
        then.append(f"{len(first)} of {pool}, what matters first{more_in}:")
    for x in first:  # one line each: _wrapped leaves TEXT_WIDTH - 15 for it
        at: str = f"{_date(x['ts'], year):>6} {x['ts'][11:16]} "
        then.append(at + textwrap.shorten(
            f"{x['id']} {x['what']}: {x['title']}", TEXT_WIDTH - 15 - len(at),
            placeholder="..."))
    on: dict[str, Any] = st["on"]
    needs: list[str] = _first(
        [f"{x['id']} {_cut(x['title'])}: {x['why']}" for x in st["needs"]],
        99 if full else LIST_MAX, "rk list --owner user")
    if st["put_off"]:
        needs.append(
            f"{'and ' if needs else ''}{_count(st['put_off'], 'question')} put off for "
            "later (rk list --type deferred --owner user)")
    return head, [
        ("You were on", [
            f"{on['title']} ({on['id']})" if on
            else "not noted (whoever stops notes it: rk add event TEXT --next TEXT)"]),
        ("Then", then),
        ("Next", [st["next"] or "not noted"]),
        ("Needs you", needs or ["nothing"]),
    ]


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


def _kinds(n: dict[str, int]) -> str:
    """`4 tasks, 25 debts and 1 deferred entry`, of {type: number}, in this order."""
    types: list[str] = [*(x for x in WORK if x in n), *(x for x in n if x not in WORK)]
    out: list[str] = [
        _count(n[x], x) if x in ("task", "debt")
        else f"{n[x]} {x} {'entry' if n[x] == 1 else 'entries'}"
        for x in types if n[x]
    ]
    return " and ".join(filter(None, (", ".join(out[:-1]), out[-1])))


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


def _chapter_rows(b: dict[str, Any]) -> Rows:
    """The chapter of a stage: why, result, turning points, what is open."""
    c: dict[str, Any] = b["chapter"]
    old: str = _sibling("rk_ledger", "ledger.py").NOT_RECORDED
    why: str = c["why"]
    if why and why != old:
        why = {"user": f'"{why}"', "agent": f"{why} (written by the agent)"}.get(
            c["why_by"], f"{why} (written afterwards)")
    if c["why_from"]:
        why += f" ({', '.join(c['why_from'])})"
    result: list[str] = [
        r["text"] + (f" ({', '.join(r['ids'])})" if r["ids"] else "")
        + (f" [{r['verdict']}]" if r["verdict"] not in ("", "supported") else "")
        for r in c["result"]
    ]
    if c["checked"]:
        result.append("checked" if c["checked"] == "yes" else c["checked"] + (
            f": {c['unchecked']}" if c["unchecked"] else ""))
    work: list[str] = [_work(c)] if _work(c) else []
    if c["to_do"]:
        work.append(f"{_count(c['to_do'], 'decision')} still to carry out")
    turns: set[str] = {t["id"] for t in c["turns"]}
    dropped: list[str] = [
        f"{x['id']} {_cut(x['title'])}" for x in c["dropped"] if x["id"] not in turns]
    show: str = f"rk list --stage {b['id']}"
    rows: Rows = [
        ("Why, result", [old]) if c["why"] == c["checked"] == old
        else ("Why", [why] if why else []),
        ("Result", [] if c["why"] == c["checked"] == old else result),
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


def _chapters_text(story: dict[str, Any], full: bool) -> list[str]:
    """The chapters, newest first; beyond TEXT_CHAPTERS only their first line."""
    out: list[str] = []
    for k, b in enumerate(reversed(story["stages"])):
        whole: bool = full or k < TEXT_CHAPTERS
        out.append(f"{b['id']} {b['title']}   "
                   + _chapter_head(b, story["project"]["last"][:4]))
        out += [*_wrapped(_chapter_rows(b)), ""] if whole else []
    return out


def render_thread(t: dict[str, Any]) -> list[str]:
    """A thread as text: each decision with its state, under it the work, its
    commits and how we know it worked."""
    out: list[str] = [f"{t['stage'] or 'outside a stage'}, from decision to proof:"]
    out += [
        f"  comes from {o['id']} {o['by'] or '-'}: {_cut(o['title'])}"
        for o in t["origin"]
    ]
    old: str = _sibling("rk_ledger", "ledger.py").NOT_RECORDED
    for r in t["rows"]:
        d: dict[str, Any] = r["decision"]
        marks: list[str] = [
            g for g in r["gaps"] if g not in (r["state"], "no reason")]
        if r["state"] not in ("", old):  # the last line counts what is from before
            marks.insert(0, r["state"] + (f": {r['then']}" if r["then"] else ""))
        tag: str = f" [{'; '.join(marks)}]" if marks else ""
        if d:
            kind: str = "" if d["type"] == "decision" else f"{d['type']} "
            home: str = (
                f" ({d['stage'] or 'outside a stage'})" if d["stage"] != t["stage"]
                else ""
            )
            out.append(f"  {d['id']} {kind}{d['by'] or '-'}: {_cut(d['title'])}"
                       f"{home}{tag}")
            if r["because"] not in ("", old):
                out.append(f"      because: {_clip(r['because'], 240)}")
        else:
            out.append(f"  no reason recorded{tag}:")
        for w in r["work"]:
            facts: list[str] = [f"through {w['via']}"] if w["via"] else []
            if w["commits"]:
                more: int = len(w["commits"]) - COMMITS_SHOWN
                facts.append("commits " + ", ".join(
                    f"{c['short']}{' ' + c['mark'] if c['mark'] else ''}"
                    for c in w["commits"][:COMMITS_SHOWN])
                    + (f" +{more}" if more > 0 else ""))
            if w["files"]:
                facts.append(_count(w["files"], "file"))
            facts += [f"check: {w['proof']}"] if w["proof"] not in ("", old) else []
            out.append(f"      {w['id']} {w['status']} ({w['by'] or '-'}) "
                       f"{_cut(w['title'])}"
                       + (f" [{'; '.join(facts)}]" if facts else ""))

    def some(rows: list[dict[str, str]]) -> str:
        more: int = len(rows) - SILENT_IDS
        return ", ".join(x["id"] for x in rows[:SILENT_IDS]) + (
            f" +{more}" if more > 0 else "")

    if t["silent"]:
        n: int = len(t["silent"])
        out.append(
            f"  {_count(n, 'decision')} without work that names "
            f"{'it' if n == 1 else 'them'}, and no word on what followed: "
            + some(t["silent"]))
    if t["rest"]:
        kinds: dict[str, int] = dict(collections.Counter(x["type"] for x in t["rest"]))
        out.append(f"  {_kinds(kinds)} finished, in no line above: {some(t['rest'])}")
    if t["why"]:
        out.append(f"  commits were not judged: {t['why']}")
    if t["commits"]:
        out.append("  commits without a task:")
        out += [
            f"      {c['short']} {c['date'][:10]} {_cut(c['subject'])}"
            for c in t["commits"]
        ]
    before: str = ", ".join(  # the viewer says it in the same words (overview.ts)
        f"{what} {_count(n, word)}" for what, word, n in (
            ("the reason of", "decision", sum(r["because"] == old for r in t["rows"])),
            ("what followed from", "decision",
             sum(r["state"] == old for r in t["rows"])),
            ("the check of", "finished task",
             sum(w["proof"] == old for r in t["rows"] for w in r["work"])),
        ) if n
    )
    if before:
        out.append(f"  {old}: {before}")
    return out


def _releases_line(story: dict[str, Any], everything: bool) -> str:
    """`releases: 0.2.10 2026-12-01 (D-223) | 0.2.9 ... | +2: rk story --all;
    since 0.2.10: 14 done, 9 decisions`; newest first."""
    rel: list[dict[str, Any]] = story["releases"]
    if not rel:
        return "releases: none marked (rk set <ID> --milestone <name>)"
    shown: list[dict[str, Any]] = rel if everything else rel[:RELEASES_SHOWN]
    parts: list[str] = [f"{r['name']} {r['date']} ({r['id']})" for r in shown]
    if len(rel) > len(shown):
        parts.append(f"+{len(rel) - len(shown)}: rk story --all")
    sr: dict[str, Any] = story["since_release"]
    n: int = sr["decisions"]
    return (f"releases: {' | '.join(parts)}; since {sr['name']}: {sr['done']} done, "
            f"{n} decision" + ("" if n == 1 else "s"))


def render_text(
    story: dict[str, Any], full: bool = False,
    threads: list[dict[str, Any]] | None = None,
) -> str:
    """The story as text: the strip, the chapters (newest first), what stands outside
    a stage. `full` adds what is open now, every release and the block of every stage
    (oldest first); a `--stage` query prints the chapter and the block of that one.
    `threads` come last."""
    stages: list[dict[str, Any]] = story["stages"]
    one: bool = bool(story["query"]["stage"])
    out: list[str] = []
    if not one:
        head, rows = _strip_rows(story, full)
        out += [head, *_wrapped(rows), ""]
    out += _chapters_text(story, full)
    p: dict[str, Any] = story["project"]
    u: dict[str, Any] = story["unstaged"]
    if u["entries"] and not one:
        kinds: str = ", ".join(f"{n} {k}" for k, n in u["by_type"].items())
        many: str = "entry" if u["entries"] == 1 else "entries"
        out.append(f"outside a stage: {u['entries']} {many}: {kinds} (rk list --all)")
        out += [f"  {x['id']} {x['status']} {x['title']}" for x in u["items"]]
        out.append("")
    if not one:
        out.append(_releases_line(story, full))
        out.append(
            f"story: {p['stages']} stages, {p['entries']} entries, "
            f"{p['first'] or '?'} .. {p['last'] or '?'}, {p['active_days']} active "
            f"days, {p['sessions']} sessions"
        )
    if full and not one:
        out += [*_now_text(story["now"]), ""]
    if full or one:
        for b in stages:
            out += [first_line(b), *_detail(b)]
    for t in threads or []:
        out += ["", *render_thread(t)]
    if not one:
        out.append("")
        out.append(
            "read an entry: rk show <ID>; one stage in full: rk story --stage S-n; "
            "as a page: rk story --format html; rk ui opens on the overview"
        )
    return "\n".join(out) + "\n"


def _now_text(now: dict[str, Any]) -> list[str]:
    out: list[str] = ["now:"]
    for s in now["stages"]:
        who: str = (
            f"claimed by {s['claim8']}" + (f" since {s['since']}" if s["since"] else "")
            if s["claim"] else "not claimed"
        )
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
    if len(out) == 1:
        out.append("  nothing open")
    return out


# ---- html ------------------------------------------------------------------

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
    return html.escape(str(text), quote=True)


def _id(eid: str) -> str:
    """An entry id with the command that shows it: a saved file has no server that a
    link could lead to."""
    t: str = _e(eid)
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _items(lst: list[dict[str, Any]], show: str = "") -> str:
    out: list[str] = []
    for x in lst:
        tags: str = " ".join(
            '<span class="pin">pin</span>' if t == "pin"
            else f'<span class="tag">{_e(t)}</span>'
            for t in _tags(x)
        )
        out.append(
            f"<li>{_id(x['id'])} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}"
            f"{' ' + tags if tags else ''}"
            f"{' <b>needs you</b>' if show == 'wait' and x['owner'] == 'user' else ''}"
            "</li>"
        )
    return "<ul>" + "".join(out) + "</ul>" if out else ""


def _more(shown: int, total: int, cmd: str) -> str:
    if total <= shown:
        return ""
    return (f'<p class="tag">+{total - shown} more: '
            f"<code>{_e(cmd)}</code></p>")


def _head(b: dict[str, Any]) -> str:
    """The first line of a stage, as markup (id, title, window, status, counts)."""
    win: str = (
        f"{_e(b['from'])} .. {_e(b['to'])}" if b["from"] else "no dates"
    )
    kinds: str = ", ".join(f"{n} {_e(p)}" for p, n in b["by_type"].items())
    claim: str = f", claimed {_e(b['claim8'])}" if b["open"] and b["claim8"] else ""
    rels: str = "".join(
        f' <span class="rel">release {_e(r)}</span>' for r in b["releases"])
    return (
        f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
        f"<span class=\"mute\">({win}, <span class=\"st-{_e(b['status'])}\">"
        f"{_e(b['status'])}</span>{claim})</span>{rels}"
        + (f" <span class=\"tag\">{b['entries']} entries: {kinds}</span>"
           if b["entries"] else "")
        + _goal_html(b)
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
    sid: str = b["id"]
    rows: list[tuple[str, str]] = []
    if b["entries"]:
        m: dict[str, int] = b["made"]
        facts: list[str] = [
            f"tasks {m['done']} done, {m['dropped']} dropped, {m['open']} open",
            f"{b['active_days']} active days",
        ]
        if b["sessions"]:
            facts.append("sessions " + " ".join(
                f"<code>{_e(s)}</code>" for s in b["sessions"]))
        if b["reopened"]:
            facts.append(f"reopened {b['reopened']}x")
        rows.append(("made", "; ".join(facts)))
    if b["releases"]:
        rows.append(("released", " ".join(
            f'<span class="rel">{_e(r)}</span>' for r in b["releases"])))
    if b["reason"] and not b["open"]:
        rows.append(("ended", _e(b["reason"])))
    if b["decided"]:
        rows.append(("decided", _items(b["decided"]) + _more(
            len(b["decided"]), b["decided_total"],
            f"rk list --stage {sid} --type decision --all")))
    if b["replaced"]:
        rows.append(("replaced", "<ul>" + "".join(
            f"<li>{_id(r['old'])} &rarr; {_id(r['new'])}</li>"
            for r in b["replaced"]) + "</ul>" + _more(
                len(b["replaced"]), b["replaced_total"], f"rk show {sid}")))
    if b["left_open"]:
        rows.append(("left open", _items(b["left_open"], "wait") + _more(
            len(b["left_open"]), b["left_open_total"], f"rk list --stage {sid}")))
    if b["files"]:
        have, of = b["files_coverage"]
        trail: str = f" (file trail: {have} of {of} done tasks)" if have < of else ""
        rows.append(("files", "<ul>" + "".join(
            f"<li><code>{_e(f['path'])}</code> <span class=\"tag\">+{f['add']} "
            f"-{f['del']}</span></li>" for f in b["files"]) + "</ul>"
            + (f'<p class="tag">+{b["files_more"]} more files</p>'
               if b["files_more"] else "") + _e(trail)))
    rows.append(("more", f"<code>rk story --stage {_e(sid)}</code> &middot; "
                         f"<code>rk list --stage {_e(sid)} --all</code>"))
    return ('<div class="body"><dl>' + "".join(
        f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl></div>")


def _strip(stages: list[dict[str, Any]], last: str) -> str:
    """Stage bars on one time axis, newest stages (STRIP_STAGES at most)."""
    dated: list[dict[str, Any]] = [b for b in stages if b["from"]][-STRIP_STAGES:]
    if not dated:
        return ""
    ords: list[int] = [
        datetime.date.fromisoformat(b["from"]).toordinal() for b in dated
    ]
    end_day: str = max([b["to"] or last or b["from"] for b in dated] + [last])
    lo: int = min(ords)
    hi: int = max(datetime.date.fromisoformat(end_day).toordinal(), lo + 1)
    span: int = hi - lo
    rows: list[str] = []
    for b, o in zip(dated, ords):
        stop: int = datetime.date.fromisoformat(
            b["to"] or end_day
        ).toordinal()
        left: float = (o - lo) * 100.0 / span
        width: float = max((stop - o) * 100.0 / span, 0.8)
        cls: str = "open" if b["open"] else "done"
        # DB-137: a short bar keeps CSS min-width (the id fits); `min()` keeps a
        # late one from running past the strip's right end
        rows.append(
            f'<div class="row"><a class="{cls}" href="#stage-{_e(b["id"])}" '
            f'style="left:min({left:.2f}%,calc(100% - 3.4em));width:{width:.2f}%" '
            f'title="{_e(b["id"])} {_e(b["title"])} {_e(b["from"])} .. '
            f'{_e(b["to"] or "now")}">{_e(b["id"])}</a></div>'
        )
    first: str = datetime.date.fromordinal(lo).isoformat()
    return (
        '<div class="strip" aria-label="stages on a time axis">'
        + "".join(rows)
        + f'<div class="axis"><span>{_e(first)}</span><span>{_e(end_day)}</span>'
        "</div></div>"
    )


def _releases_html(story: dict[str, Any]) -> str:
    """The Releases strip: one card per release, newest first, with its date, its
    entry and the stage it belongs to; and what happened since the newest."""
    rel: list[dict[str, Any]] = story["releases"]
    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        '<div class="card"><span class="rel">' + _e(r["name"]) + "</span> "
        f"{_e(r['date'])} {_id(r['id'])}"
        + (f' <a class="id" href="#stage-{_e(r["stage"])}">{_e(r["stage"])}</a>'
           if r["stage"] else "")
        + "</div>"
        for r in rel[:HTML_MONTHS]
    )
    more: str = (f'<p class="tag">+{len(rel) - HTML_MONTHS} older: '
                 "<code>rk story --all</code></p>" if len(rel) > HTML_MONTHS else "")
    sr: dict[str, Any] = story["since_release"]
    n: int = sr["decisions"]
    return (
        f'<section id="releases"><h2>Releases</h2><div class="rels">{cards}</div>'
        f'{more}<p class="mute">Since {_e(sr["name"])}: {sr["done"]} '
        f'{"task" if sr["done"] == 1 else "tasks"} done, '
        f'{n} decision{"" if n == 1 else "s"}.</p></section>'
    )


def _now_html(now: dict[str, Any]) -> str:
    out: list[str] = ['<section id="now"><h2>Now</h2>']
    for s in now["stages"]:
        who: str = (
            f"claimed by <code>{_e(s['claim8'])}</code>"
            + (f" since {_e(s['since'])}" if s["since"] else "")
            if s["claim"] else "not claimed by a session"
        )
        out.append(
            f'<div class="card live" id="stage-{_e(s["id"])}">'
            f"{_id(s['id'])} <b>{_e(s['title'])}</b> "
            f'<span class="mute">{who}</span>{_goal_html(s)}'
        )
        if s["running"]:
            out.append("<h3>Running</h3>" + _items(s["running"]) + _more(
                len(s["running"]), s["running_total"],
                f"rk list --stage {s['id']} --status running"))
        else:
            out.append('<p class="mute">nothing running</p>')
        if s["needs_you"]:
            out.append('<h3>Waiting for you</h3>' + _items(
                s["needs_you"]) + _more(
                    len(s["needs_you"]), s["needs_you_total"],
                    f"rk list --stage {s['id']} --owner user"))
        if s["decided"]:
            out.append("<h3>Decided (pinned first)</h3>" + _items(
                s["decided"]) + _more(
                    len(s["decided"]), s["decided_total"],
                    f"rk list --stage {s['id']} --type decision --all"))
        out.append("</div>")
    if now["other_running"]:
        out.append('<div class="card live"><h3>Running outside an open stage</h3>'
                   + _items(now["other_running"]) + "</div>")
    if not now["stages"] and not now["other_running"]:
        out.append('<p class="mute">no stage is open</p>')
    if now["planned"]:
        out.append('<div class="card"><h3>Planned</h3><ul>' + "".join(
            f"<li>{_id(x['id'])} {_e(x['title'])}</li>"
            for x in now["planned"]) + "</ul></div>")
    out.append("</section>")
    return "".join(out)


def _rows_html(rows: Rows) -> str:
    """`rows` as markup, each id in them as `_id` shows one."""

    def line(text: str) -> str:
        return ANY_ID_RE.sub(lambda m: _id(m[0]), _e(text))

    return '<div class="body"><dl>' + "".join(
        f"<dt>{_e(label)}</dt><dd>{'<br>'.join(line(x) for x in lines)}</dd>"
        for label, lines in rows
    ) + "</dl></div>"


def _overview_html(story: dict[str, Any]) -> str:
    """The strip and the chapters, newest first: what `rk story` prints."""
    head, rows = _strip_rows(story)
    year: str = story["project"]["last"][:4]
    out: list[str] = [
        f'<section id="overview"><h2>{_e(head)}</h2><div class="card">'
        f"{_rows_html(rows)}</div></section>",
        '<section id="chapters"><h2>Stages, newest first</h2>',
    ]
    for k, b in enumerate(reversed(story["stages"])):
        op: str = " open" if b["open"] or k < HTML_OPEN_CLOSED else ""
        out.append(
            f'<details class="stage" id="chapter-{_e(b["id"])}"{op}><summary>'
            f"{_id(b['id'])} <b>{_e(b['title'])}</b> "
            f'<span class="mute">{_e(_chapter_head(b, year))}</span></summary>'
            f"{_rows_html(_chapter_rows(b))}</details>"
        )
    if not story["stages"]:
        out.append('<p class="mute">no stage yet</p>')
    return "".join([*out, "</section>"])


def _month(b: dict[str, Any]) -> str:
    return (b["to"] or b["from"] or b["last"])[:7] or "undated"


def render_html(story: dict[str, Any]) -> str:
    """One self-contained page to save: summary, the overview (strip and chapters),
    releases, the stages on a time axis, the now block, then the closed stages newest
    first by month; older stages fold, the oldest months to one line. An id is text
    with `rk show <ID>` as its hint."""
    p: dict[str, Any] = story["project"]
    stages: list[dict[str, Any]] = story["stages"]
    # newest month first, inside a month the later stage first (sorted is stable)
    past: list[dict[str, Any]] = sorted(
        [b for b in stages if not b["open"] and b["status"] != "planned"][::-1],
        key=_month, reverse=True,
    )
    by_month: dict[str, list[dict[str, Any]]] = {}
    for b in past:
        by_month.setdefault(_month(b), []).append(b)
    months: list[str] = list(by_month)  # newest first: past is newest first
    parts: list[str] = [
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Project story</title><style>{CSS}</style></head><body><main>",
        "<h1>Project story</h1>",
        '<p class="mute">A saved copy, its ids are plain text. <code>rk ui</code> '
        "opens on the overview, where they are links.</p>",
        f'<p class="mute">{p["stages"]} stages, {p["entries"]} entries, '
        f'{_e(p["first"] or "?")} .. {_e(p["last"] or "?")}, {p["active_days"]} '
        f'active days, {p["sessions"]} sessions. Find any entry with '
        "<code>rk show &lt;ID&gt;</code>.</p>",
        _overview_html(story),
        _releases_html(story),
        _strip(stages, p["last"]),
        _now_html(story["now"]),
        '<section id="past"><h2>Past stages, newest first</h2>',
    ]
    shown: int = 0
    if not past:
        parts.append('<p class="mute">no closed stage yet</p>')
    for k, mo in enumerate(months):
        group: list[dict[str, Any]] = by_month[mo]
        if k >= HTML_MONTHS:  # one line per old month
            ids: str = ", ".join(_id(b["id"]) for b in group)
            n: int = sum(b["entries"] for b in group)
            parts.append(f'<p><b>{_e(mo)}</b> {ids} <span class="tag">{n} entries'
                         "</span></p>")
            continue
        parts.append(f"<h3>{_e(mo)}</h3>")
        for b in group:
            op: str = " open" if shown < HTML_OPEN_CLOSED else ""
            shown += 1
            parts.append(
                f'<details class="stage" id="stage-{_e(b["id"])}"{op}>'
                f"<summary>{_head(b)}</summary>"
                f"{_body(b)}</details>"
            )
    u: dict[str, Any] = story["unstaged"]
    if u["entries"]:
        kinds: str = ", ".join(f"{n} {_e(k)}" for k, n in u["by_type"].items())
        many: str = "entry" if u["entries"] == 1 else "entries"
        parts.append(f'<p class="mute">Outside a stage: {u["entries"]} {many} '
                     f"({kinds}). <code>rk list --all</code></p>"
                     + _items(u["items"]))
    parts.append("</section></main></body></html>\n")
    return "".join(parts)


# ---- trace -----------------------------------------------------------------

HUB: int = 12  # a node linked from or to more entries is listed, not walked through
TRACE_NODES: int = 30
TRACE_LINES: int = 40
TRACE_PER_PARENT: int = 3  # nodes shown under one parent from the second step on
ID_RE: re.Pattern[str] = re.compile(r"^[A-Z]{1,3}-[1-9][0-9]*$")
ANY_ID_RE: re.Pattern[str] = re.compile(r"\b[A-Z]{1,3}-[1-9][0-9]*\b")
COMMIT_RE: re.Pattern[str] = re.compile(r"^[0-9a-fA-F]{7,40}$")
# up: why an entry exists; down: what came of it. Label by the neighbour's type.
UP_LABELS: dict[str, str] = {
    "deferred": "BECAUSE OF", "debt": "BECAUSE OF", "decision": "RULED BY",
    "task": "FOLLOWS",
}
DOWN_LABELS: dict[str, str] = {
    "task": "BUILT BY", "debt": "RAISED", "deferred": "RAISED",
    "decision": "DECIDED AFTER",
}
DOWN_ORDER: tuple[str, ...] = (
    "BUILT BY", "WORK", "CHECKED BY", "REVIEW", "THEN", "RAISED", "DECIDED AFTER")
# nothing is built or checked by a task that is not finished: its heading in the text
UNFINISHED_HEADS: dict[str, str] = {"BUILT BY": "WORK", "CHECKED BY": "REVIEW"}
CHECKER_RE: re.Pattern[str] = re.compile(r"^(crit|blind)\d*$")  # a critic's name
CHECKS_MAX: int = 3  # reviews named for a task, newest first
FINISHED: tuple[str, ...] = ("done", "staged")  # built; a missing check is said
# the tasks a title names: "T-6", "T-2..T-4", "T-120 to T-126", "T-309-T-316"
NAMED_RE: re.Pattern[str] = re.compile(
    r"\bT-(\d+)(?:(?:\s*\.\.\s*(?:T-)?|\s+to\s+T-|\s*-\s*T-)(\d+))?")


def _is_review(e: dict[str, Any]) -> bool:
    return e["type"] == "task" and bool(
        e["title"].lower().startswith("review") or CHECKER_RE.match(e["owner"]))


def _named(title: str) -> set[str]:
    out: set[str] = set()
    for m in NAMED_RE.finditer(title):
        a, b = int(m[1]), int(m[2] or m[1])
        out |= {f"T-{k}" for k in (range(a, b + 1) if 0 < b - a <= 50 else (a, b))}
    return out


def _critic(owner: str) -> str:
    """`owner` if it names who looked: a review of the lead or the user's is mostly
    only kept by them."""
    return owner if owner == "critic" or CHECKER_RE.match(owner) else ""


def _holders(repo: Path) -> dict[str, list[str]]:
    """Who held each entry from its first start on, in order, each once. The index
    keeps no owners, so this reads the ledger."""
    out: dict[str, list[str]] = {}
    owner: dict[str, str] = {}
    events: list[tuple[int, dict[str, Any]]] = _sibling(
        "rk_ledger", "ledger.py").read_events(repo)
    for _, ev in events:
        eid: str = ev["id"]
        f: dict[str, Any] = ev["f"]
        if "owner" in f:
            owner[eid] = str(f["owner"])
        if f.get("status") == "running":
            out.setdefault(eid, [])
        if eid in out and owner.get(eid) and owner[eid] not in out[eid]:
            out[eid].append(owner[eid])
    return out


def _built(
    ents: dict[str, dict[str, Any]], nbr: dict[str, set[str]], eid: str
) -> dict[str, Any]:
    """Who built task `eid` and how we know it works (T-561), {} for any other entry.
    Its reviews are those written after it that are linked with it in either direction
    or name it in their title (only looked at, so a hub has them too): `checks` the
    finished ones, newest first (`checks_more`: how many more), `pending` the open and
    running ones. `by` of a review is the critic, "" for another owner. `checked` =
    the task's own --checked text; `review` = it is a review itself (then only that is
    said of it)."""
    e: dict[str, Any] = ents[eid]
    if e["type"] != "task":
        return {}
    reviews: list[dict[str, Any]] = sorted(
        (r for r in (ents[n] for n in nbr[eid] | e.get("named_in", set()))
         if _is_review(r) and r["first_line"] > e["first_line"]),
        key=lambda r: r["first_line"], reverse=True,
    )
    checks: list[dict[str, str]]
    pending: list[dict[str, str]]
    checks, pending = (
        [{"id": r["id"], "owner": r["owner"], "status": r["status"],
          "by": _critic(r["owner"])} for r in reviews if r["status"] in wanted]
        for wanted in (FINISHED, ("open", "running"))
    )
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    text: str = ledger.proof(SimpleNamespace(**e))
    review: bool = _is_review(e)
    return {
        "built": ", ".join(e.get("holders") or filter(None, [e["owner"]])),
        "checks": checks[:CHECKS_MAX],
        "checks_more": max(0, len(checks) - CHECKS_MAX),
        "pending": pending[:CHECKS_MAX],
        "checked": "" if text in (ledger.NOT_CHECKED, ledger.NOT_RECORDED) else text,
        "review": review,
        **({"by": _critic(e["owner"])} if review else {}),
    }


def _label(side: str, parent: dict[str, Any], n: dict[str, Any]) -> str:
    if side == "up":
        return UP_LABELS.get(n["type"], "EARLIER")
    if _is_review(n):
        return "CHECKED BY"
    if n["type"] == "task" and parent["type"] == "task":
        return "THEN"
    return DOWN_LABELS.get(n["type"], "LATER")


def _graph(
    con: sqlite3.Connection,
) -> tuple[dict[str, dict[str, Any]], dict[str, set[str]]]:
    """Entries by id (stored json plus `first_line`) and the link graph both ways.
    A link that only records a supersede is no edge: the chain is shown inline."""
    ents: dict[str, dict[str, Any]] = {}
    for r in _all(con, "SELECT id, first_line, json FROM entries"):
        d: dict[str, Any] = json.loads(r["json"])
        d["first_line"] = r["first_line"]
        d["pin"] = d["extra"].get("pin") is True
        ents[r["id"]] = d
    nbr: dict[str, set[str]] = {i: set() for i in ents}
    for e in ents.values():
        for dst in e["links"]:
            if dst in ents and dst != e["id"] and dst != e["extra"].get("supersedes"):
                nbr[e["id"]].add(dst)
                nbr[dst].add(e["id"])
    for e in ents.values():  # `named_in`: the reviews whose title names a task
        if _is_review(e):
            for t in _named(e["title"]) - {e["id"]}:
                if t in ents:
                    ents[t].setdefault("named_in", set()).add(e["id"])
    return ents, nbr


def _chain(ents: dict[str, dict[str, Any]], root: str) -> list[str]:
    """The supersede chain through `root`, oldest first: [D-1, D-3, D-8]."""
    out: list[str] = [root]
    seen: set[str] = {root}
    cur: object = ents[root]["extra"].get("supersedes")
    while isinstance(cur, str) and cur in ents and cur not in seen:
        out.insert(0, cur)
        seen.add(cur)
        cur = ents[cur]["extra"].get("supersedes")
    cur = ents[root]["extra"].get("superseded_by")
    while isinstance(cur, str) and cur in ents and cur not in seen:
        out.append(cur)
        seen.add(cur)
        cur = ents[cur]["extra"].get("superseded_by")
    return out


def _tnode(
    e: dict[str, Any], depth: int, side: str, label: str, parent: str
) -> dict[str, Any]:
    out: dict[str, Any] = {
        **_brief(e), "depth": depth, "side": side, "label": label,
        "parent": parent, "pin": e["pin"], "more": 0, "date": _day(e["created"]),
    }
    if e["type"] == "task":
        out["branch"] = e.get("branch") or ""
        out["commits"] = len(e.get("commits") or [])
        out["files"] = len(e.get("files") or [])
    return out


def trace(
    con: sqlite3.Connection, root: str, depth: int = 2, side: str = "both",
    repo: Path | None = None,
) -> dict[str, Any]:
    """The lineage of an entry (`root` an id), of a file (`root` a repo path) or, with
    `repo`, of a commit (`root` 7 to 40 hex digits that are no path in the index).

    Entry: `up` = what it links to and came from, `down` = what links to it, each
    side walked `depth` steps in time order (a neighbour created before a node is
    upstream of it, after is downstream); the supersede chain inline; stages are
    never walked. Path: the entries that name the file (changed it, renamed it or
    cite it), newest first, each with the decisions and events behind it. Commit: the
    entries that hold it or that its message names (`trail.of_commit`), each with its
    own lineage of one step in `entries`. Caps: TRACE_NODES nodes in all; a node with
    more than HUB links is listed but not walked through (`cut`). Raises KeyError for
    an id that is not in the ledger and a hash that git does not know."""
    ents, nbr = _graph(con)
    if repo is not None:
        for i, held in _holders(repo).items():
            if i in ents:
                ents[i]["holders"] = held
    if ID_RE.match(root):
        if root not in ents:
            raise KeyError(root)
        return _trace_entry(con, ents, nbr, root, depth, side)
    if repo is None or not COMMIT_RE.match(root) or con.execute(
        "SELECT 1 FROM files WHERE path = ?", (root,)
    ).fetchone():
        return _trace_path(con, ents, nbr, root)
    c: Any = _sibling("rk_trail", "trail.py").of_commit(repo, root)
    if c is None:
        raise KeyError(root)
    return {
        "root": c.short, "kind": "commit",
        "head": {
            "hash": c.hash, "short": c.short, "date": c.date, "subject": c.subject,
            "source": c.source, "why": c.why,
        },
        "entries": [_trace_entry(con, ents, nbr, i, 1, side) for i in c.tasks],
        "nodes": [], "edges": [], "cut": [], "open_ends": [],
    }


def _open_ends(nodes: list[dict[str, Any]]) -> list[str]:
    return [n["id"] for n in nodes if n["status"] in OPEN_STATUSES + ("planned",)]


def _stage_note(
    con: sqlite3.Connection, ents: dict[str, dict[str, Any]], e: dict[str, Any]
) -> dict[str, str]:
    st: dict[str, Any] | None = ents.get(e["stage"]) if e["stage"] else None
    if st is None:
        return {"id": "", "status": "", "closed": ""}
    ends: list[Any] = con.execute(
        "SELECT ts FROM events WHERE id = ? AND status IN "
        "('done', 'dropped', 'shelved') ORDER BY line DESC LIMIT 1", (st["id"],)
    ).fetchall()
    closed: str = _day(ends[0][0]) if ends and st["status"] in CLOSED else ""
    return {"id": st["id"], "status": st["status"], "closed": closed}


def _sentences(text: str, n: int) -> str:
    """The first `n` sentences of a description, on one line."""
    one: str = " ".join(text.split())
    parts: list[str] = re.findall(r".+?[.!?](?:\s|$)|.+$", one)
    return _clip(" ".join(p.strip() for p in parts[:n]), 240)


def _trace_entry(
    con: sqlite3.Connection,
    ents: dict[str, dict[str, Any]],
    nbr: dict[str, set[str]],
    root: str,
    depth: int,
    side: str,
) -> dict[str, Any]:
    r: dict[str, Any] = ents[root]
    nodes: list[dict[str, Any]] = []
    cut: list[dict[str, str]] = []
    edges: list[dict[str, str]] = []
    seen: set[str] = {root}
    budget: int = TRACE_NODES
    for sd in ("up", "down"):
        if side not in ("both", sd):
            continue
        frontier: list[str] = [root]
        for level in range(1, max(depth, 1) + 1):
            nxt: list[str] = []
            for p in frontier:
                if p != root and len(nbr[p]) > HUB:
                    cut.append({"id": p, "why": f"hub: {len(nbr[p])} links"})
                    continue
                here: int = ents[p]["first_line"]
                found: list[str] = sorted(
                    (n for n in nbr[p] if n not in seen and (
                        ents[n]["first_line"] < here if sd == "up"
                        else ents[n]["first_line"] > here)),
                    key=lambda n: ents[n]["first_line"],
                )
                shown: int = 0
                for n in found:
                    if level >= 2 and shown >= TRACE_PER_PARENT:
                        break
                    if budget <= 0:
                        cut.append({"id": n, "why": "node cap", "side": sd})
                        continue
                    seen.add(n)
                    budget -= 1
                    shown += 1
                    nodes.append(_tnode(
                        ents[n], level, sd, _label(sd, ents[p], ents[n]), p))
                    edges.append({"a": n, "b": p} if sd == "up" else {"a": p, "b": n})
                    nxt.append(n)
                if level >= 2 and len(found) > shown:
                    for x in nodes:
                        if x["id"] == p:
                            x["more"] = len(found) - shown
            frontier = nxt
    for x in nodes:
        x.update(_built(ents, nbr, x["id"]))
    chain: list[str] = _chain(ents, root)
    return {
        "root": root, "kind": "entry",
        "head": {
            **_brief(r), **_built(ents, nbr, root),
            "pin": r["pin"], "created": _minute(r["created"]),
            "desc": _sentences(r.get("desc") or "", 2),
            "stage": _stage_note(con, ents, r),
            "chain": chain,
            "superseded_by": str(r["extra"].get("superseded_by", "")),
            "in_force": chain[-1] if len(chain) > 1 else "",
        },
        "nodes": nodes, "edges": edges, "cut": cut,
        "open_ends": _open_ends(nodes),
    }


def _trace_path(
    con: sqlite3.Connection,
    ents: dict[str, dict[str, Any]],
    nbr: dict[str, set[str]],
    path: str,
) -> dict[str, Any]:
    """Entries that name `path`, newest first, with the decisions and events behind
    them (a decision may have become an event, D-641)."""
    rkindex: ModuleType = _sibling("rk_index", "rkindex.py")
    if os.path.isabs(path):  # the index knows the project by its real path
        path = os.path.realpath(path)
    norm: str = rkindex._file_key(con, path) or rkindex._norm(path)
    hits: dict[str, str] = {}
    for r in con.execute("SELECT id, kind FROM files WHERE path = ?", (norm,)):
        if r[0] in ents and (r[0] not in hits or r[1] == "file"):
            hits[r[0]] = r[1]
    ordered: list[str] = sorted(
        hits, key=lambda i: (ents[i]["updated"], ents[i]["first_line"]), reverse=True
    )
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    cut: list[dict[str, str]] = []
    seen: set[str] = set(ordered)
    labels: dict[str, str] = {
        "file": "CHANGED BY", "old": "RENAMED BY", "ref": "NAMED BY"}
    for i in ordered:
        if len(nodes) >= TRACE_NODES:
            cut.append({"id": i, "why": "node cap"})
            continue
        e: dict[str, Any] = ents[i]
        node: dict[str, Any] = _tnode(e, 1, "down", labels[hits[i]], "")
        mine: list[dict[str, Any]] = [
            f for f in e.get("files") or [] if norm in (f["path"], f["old"])
        ]
        node["add"] = sum(max(f["add"], 0) for f in mine)
        node["del"] = sum(max(f["del"], 0) for f in mine)
        node["commit"] = mine[0]["commit"] if mine else ""
        nodes.append(node)
        for n in sorted(nbr[i], key=lambda x: ents[x]["first_line"]):
            if (ents[n]["type"] not in ("decision", "event") or n in seen
                    or ents[n]["first_line"] > e["first_line"]):
                continue  # what is behind it was created before it
            if len(nodes) >= TRACE_NODES:
                cut.append({"id": n, "why": "node cap"})
                continue
            seen.add(n)
            nodes.append(_tnode(ents[n], 2, "up", _label("up", e, ents[n]), i))
            edges.append({"a": n, "b": i})
    for x in nodes:
        x.update(_built(ents, nbr, x["id"]))
    traced: int = sum(1 for k in hits.values() if k != "ref")
    return {
        "root": norm, "kind": "path",
        "head": {"named_by": len(hits), "traced": traced},
        "nodes": nodes, "edges": edges, "cut": cut,
        "open_ends": _open_ends([n for n in nodes if n["depth"] == 1]),
    }


def _tline(n: dict[str, Any]) -> str:
    """`T-1 task done (lead) title [pin] [branch, 1 commit, 2 files]`."""
    tail: str = ""
    if n["type"] == "task" and (n.get("commits") or n.get("files")):
        bits: list[str] = [n["branch"]] if n.get("branch") else []
        if n.get("commits"):
            bits.append(_count(n["commits"], "commit"))
        if n.get("files"):
            bits.append(_count(n["files"], "file"))
        tail = f" [{', '.join(bits)}]"
    pin: str = " [pin]" if n.get("pin") else ""
    return (f"{n['id']} {n['type']} {n['status']} ({n['owner'] or '-'}) "
            f"{_clip(n['title'], 70)}{pin}{tail}{_who(n)}")


def _who(n: dict[str, Any]) -> str:
    """` | built by exp33, checked by crit38 (T-539)`, of an unfinished task
    ` | owner: exp33`, of a review ` | reviewed by crit38`; "" for what is no task
    and under CHECKED BY, which names the review."""
    if "checks" not in n or n.get("label") == "CHECKED BY":
        return ""
    if n["status"] not in FINISHED:
        return f" | owner: {n['owner']}" if n["owner"] else ""
    if n["review"]:
        return f" | reviewed by {n['by']}" if n["by"] else " | a review"
    bits: list[str] = [f"built by {n['built']}"] if n["built"] else []
    if n["checks"]:
        said: list[str] = []
        last: str = ""
        for c in n["checks"]:  # "by crit2 (T-9), crit1 (T-8), in T-3"
            word: str = "by " if c["by"] else "in "
            who: str = f"{c['by']} ({c['id']})" if c["by"] else c["id"]
            said.append(who if word == last else word + who)
            last = word
        more: str = f", + {n['checks_more']} more" if n["checks_more"] else ""
        bits.append("checked " + ", ".join(said) + more)
    elif n["checked"]:
        bits.append(f"checked: {_clip(' '.join(n['checked'].split()), 60)}")
    else:
        bits.append("no check recorded")
    bits += [
        f"review {c['status']}: " + (f"{c['by']} ({c['id']})" if c["by"] else c["id"])
        for c in n["pending"]
    ]
    return " | " + ", ".join(bits)


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def _heading(n: dict[str, Any]) -> str:
    """The word over a node in the text; its label stays the relation."""
    if n["status"] in FINISHED:
        return n["label"]
    return UNFINISHED_HEADS.get(n["label"], n["label"])


def render_trace(tr: dict[str, Any]) -> str:
    """The trace as text, at most TRACE_LINES lines; a cut ends in the command that
    shows everything."""
    out: list[str] = []
    h: dict[str, Any] = tr["head"]
    nodes: list[dict[str, Any]] = tr["nodes"]

    printed: set[str] = set()  # a node hanging under several parents prints once

    def below(pid: str, indent: int) -> None:
        """The nodes hanging under `pid`, each deeper step two columns in."""
        for k in (x for x in nodes if x["parent"] == pid and x["id"] not in printed):
            printed.add(k["id"])
            out.append(f"{' ' * indent}{_heading(k)}: {_tline(k)}")
            below(k["id"], indent + 2)
        up: dict[str, Any] = next((x for x in nodes if x["id"] == pid), {})
        if up.get("more"):
            out.append(f"{' ' * indent}+ {up['more']} more")

    if tr["kind"] == "path":
        out.append(
            f"{tr['root']}  named by "
            f"{h['named_by']} {'entry' if h['named_by'] == 1 else 'entries'} "
            f"(file trail: {h['traced']} traced, {h['named_by'] - h['traced']} "
            "by reference only)")
        # tasks that carry one commit's +/- (integration lines) print it once
        groups: list[list[dict[str, Any]]] = []
        by_commit: dict[tuple[str, int, int], list[dict[str, Any]]] = {}
        for n in (x for x in nodes if x["depth"] == 1):
            key: tuple[str, int, int] = (n["commit"], n["add"], n["del"])
            if n["label"] != "NAMED BY" and n["commit"] and key in by_commit:
                by_commit[key].append(n)
                continue
            groups.append([n])
            if n["label"] != "NAMED BY" and n["commit"]:
                by_commit[key] = groups[-1]
        for grp in groups:
            n = grp[0]
            size: str = f" +{n['add']} -{n['del']}" if n["label"] != "NAMED BY" else ""
            same: str = (f" (same commit {n['commit']}: "
                         f"{', '.join(x['id'] for x in grp[1:])})"
                         if len(grp) > 1 else "")
            out.append(f"  {n['label']}  {_tline(n)}{size} {n['date']}{same}")
            for x in grp:
                below(x["id"], 6)
        if not nodes:
            out.append("  no entry names this path (file trail: traced tasks only)")
    elif tr["kind"] == "commit":
        out.append(f"commit {h['short']} {h['date'][:10]} {h['subject']}")
        ids: list[str] = [x["root"] for x in tr["entries"]]
        if len(ids) > 1:  # a release names dozens: the line cap hides most of them
            out.append(f"  names {', '.join(ids)}")
        for x in tr["entries"]:
            out += render_trace(x).splitlines()
        if h["source"] == "none":
            out.append("  no task needed")
        elif not ids:
            out.append(f"  {h['why']}: rk trail --settle {h['short']}=T-<n>|none")
    else:
        st: dict[str, str] = h["stage"]
        stage: str = ""
        if st["id"]:
            stage = f" in {st['id']}" + (
                f" (closed {st['closed']})" if st["closed"] else f" ({st['status']})")
        out.append(f"{tr['root']} {h['type']} {h['status']} ({h['owner'] or '-'})"
                   f"{stage}, created {h['created']}" + (" [pin]" if h["pin"] else "")
                   + _who(h))
        if h["superseded_by"]:
            out.append(f"  SUPERSEDED by {h['superseded_by']}; in force now: "
                       f"{h['in_force']}")
        if len(h["chain"]) > 1:
            out.append("  chain: " + " -> ".join(h["chain"]))
        out.append(f"  {h['title']}")
        if h["desc"]:
            out.append(f"  {h['desc']}")
        for sd, title in (("up", "UP: why it exists"),
                          ("down", "DOWN: what came of it")):
            mine: list[dict[str, Any]] = [
                n for n in nodes if n["side"] == sd and n["depth"] == 1]
            if not mine:
                continue
            out.append(title)
            present: list[str] = list(dict.fromkeys(map(_heading, mine)))
            order: list[str] = (
                present if sd == "up"
                else [x for x in DOWN_ORDER if x in present]
                + [x for x in present if x not in DOWN_ORDER]
            )
            for lab in order:
                out.append(f"  {lab}")
                for n in (x for x in mine if _heading(x) == lab):
                    out.append(f"    {_tline(n)}")
                    below(n["id"], 6)
    foot: list[str] = []
    if tr["open_ends"]:
        ends: list[str] = tr["open_ends"]
        foot.append("open ends: " + ", ".join(ends[:8])
                    + (f" +{len(ends) - 8}" if len(ends) > 8 else ""))
    if tr["cut"]:
        foot.append("not expanded: " + ", ".join(
            f"{c['id']} ({c['why']})" for c in tr["cut"][:6])
            + (f" +{len(tr['cut']) - 6}" if len(tr["cut"]) > 6 else ""))
    room: int = TRACE_LINES - len(foot)
    if len(out) > room:
        out = out[: room - 1] + [
            f"... {len(out) - room + 1} more lines: rk trace {tr['root']} --json"]
    return "\n".join(out + foot) + "\n"


# ---- cli -------------------------------------------------------------------


def _since(value: str) -> str:
    if value == "":  # the default
        return value
    if not DAY_RE.match(value):
        raise argparse.ArgumentTypeError(f"want YYYY-MM-DD, got {value!r}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a day: {value!r}") from None
    return value


def _trace_main(argv: list[str]) -> int:
    p: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="rk trace",
        description="What led to an entry and what came of it, which entries touched "
        "a file, or what a commit was for. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("root", metavar="ID|PATH|COMMIT",
                   help="an entry id, a repo path or a commit (7 to 40 hex digits)")
    p.add_argument("--repo", type=Path, help="dir holding pm/ledger.jsonl")
    side: Any = p.add_mutually_exclusive_group()
    side.add_argument("--up", action="store_true", help="only what led to it")
    side.add_argument("--down", action="store_true", help="only what came of it")
    p.add_argument("--depth", type=int, default=2, choices=range(1, 7),
                   metavar="N", help="steps from the root (1 to 6; default 2)")
    p.add_argument("--json", action="store_true", help="the graph as one JSON line")
    a: argparse.Namespace = p.parse_args(argv)
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        repo: Path = (
            ledger.find_repo(a.repo, explicit=True) if a.repo
            else ledger.find_repo(Path.cwd())
        )
        con: sqlite3.Connection = _sibling("rk_index", "rkindex.py").open_index(repo)
        try:
            tr: dict[str, Any] = trace(
                con, a.root, a.depth, "up" if a.up else "down" if a.down else "both",
                repo)
        finally:
            con.close()
    except ledger.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyError:
        what: str = "entry" if ID_RE.match(a.root) else "commit or file"
        print(f"error: no {what} {a.root}", file=sys.stderr)
        return 1
    _sibling("rk_recall", "recall.py").note_search(repo, ledger.session_id())
    if a.json:
        print(json.dumps(tr))
    else:
        sys.stdout.write(render_trace(tr))
    return 0


def main(argv: list[str]) -> int:
    """`rk story ...` or `rk trace ...`; `argv[0]` is the command name when rk.py
    passes it (no name: `story`)."""
    if argv and argv[0] in COMMANDS:
        cmd: str = argv[0]
        argv = argv[1:]
    else:
        cmd = "story"
    if cmd == "trace":
        return _trace_main(argv)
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
    a: argparse.Namespace = p.parse_args(argv)
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        repo: Path = (
            ledger.find_repo(a.repo, explicit=True) if a.repo
            else ledger.find_repo(Path.cwd())
        )
        con: sqlite3.Connection = _sibling("rk_index", "rkindex.py").open_index(repo)
        try:
            visit: str = last_visit(repo, STATE_DIR)
            data: dict[str, Any] = build(
                con, a.stage, a.since, repo, visit, lines_then(repo, STATE_DIR, visit))
            threads: list[dict[str, Any]] = [
                thread(con, repo, b["id"]) for b in data["stages"]
                if a.format == "text" and (a.stage or a.full and b["open"])
            ]
        finally:
            con.close()
    except ledger.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if a.stage and not data["stages"]:
        print(f"error: no stage {a.stage}", file=sys.stderr)
        return 1
    _sibling("rk_recall", "recall.py").note_search(repo, ledger.session_id())
    if a.format == "json":
        print(json.dumps(data))
    elif a.format == "html":
        sys.stdout.write(render_html(data))
    else:
        sys.stdout.write(render_text(data, a.full, threads))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
