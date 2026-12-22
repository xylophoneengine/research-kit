#!/usr/bin/env python3
"""rk story: how a project evolved, stage by stage, and where it is now.

Reads the derived index (rkindex.py: tables entries, events) and builds one
digest per stage; nothing here folds the ledger or writes a file. Three forms of
the same data: `render_text` (the CLI), the `build` dict itself (`--format json`,
GET /api/story) and `render_html` (`--format html`, GET /story: one
self-contained page, no script, no external URL).

Usage:
  rk story [--repo DIR] [--stage S-n] [--since YYYY-MM-DD]
           [--format text|json|html] [--full | --all]
  rk trace <ID | PATH> [--repo DIR] [--up | --down] [--depth N]
           [--json]

`rk trace` walks the links of one entry (what led to it, what came of it) or lists
the entries that touched or named one file; same index, nothing written.
"""

from __future__ import annotations

import argparse
import datetime
import html
import json
import re
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

COMMANDS: tuple[str, ...] = ("story", "trace")  # the names rk.py hands to main()

CLOSED: tuple[str, ...] = ("done", "dropped", "superseded", "shelved")
OPEN_STATUSES: tuple[str, ...] = ("open", "running", "staged")
DAY_RE: re.Pattern[str] = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TITLE_MAX: int = 100  # clip of a title in the story (concepts 5: 100, not 80)
LIST_MAX: int = 5  # entries per list kept in the data; text shows TEXT_MAX
TEXT_MAX: int = 3
RUNNING_MAX: int = 10  # running entries named in the now block
TEXT_FULL_CLOSED: int = 1  # newest closed stages printed in full by default
TEXT_SHORT_CLOSED: int = 6  # the next ones: two lines each; older: one line
HTML_OPEN_CLOSED: int = 3  # newest closed stages unfolded in the page
HTML_MONTHS: int = 12  # older months fold to one line each
STRIP_STAGES: int = 40  # stage bars in the page's time strip
RELEASES_SHOWN: int = 4  # in the `releases:` line; --all lists them all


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


def _prefixes(con: sqlite3.Connection) -> dict[str, str]:
    """{type: id prefix} of the project, pm/kinds included; rk's own types when a
    file there cannot be read."""
    ledger: ModuleType = _sibling("rk_ledger", "ledger.py")
    try:
        (path,) = _all(con, "SELECT value FROM meta WHERE key = 'ledger_path'")
        types: dict[str, str] = ledger.known_types(Path(path["value"]).parents[1])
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
    """Releases, newest first, and what happened since the newest.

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
            "name": name, "id": e["id"], "line": anchor["line"],
            "date": date if isinstance(date, str) and DAY_RE.match(date)
            else _day(anchor["ts"]),
            "stage": e["id"] if e["type"] == "stage" else e["stage"],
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
    return [
        {k: r[k] for k in ("name", "date", "id", "stage")} for r in ordered
    ], since


def build(
    con: sqlite3.Connection, stage: str = "", since: str = ""
) -> dict[str, Any]:
    """The story as JSON-ready data, from an open index (rkindex.open_index).

    `stage`: only that stage's block (`stages` is empty for an unknown id).
    `since`: only stages that are open or planned, or have an event on or after
    that day. `releases`, `now`, `project` and `unstaged` always describe the
    whole ledger. Stages are in ledger order (oldest first); a renderer may
    reverse them."""
    rows: list[dict[str, Any]] = _all(
        con,
        "SELECT id, type, title, status, owner, stage, created, updated, "
        "json FROM entries ORDER BY first_line",
    )
    ents: list[dict[str, Any]] = []
    for r in rows:
        e: dict[str, Any] = json.loads(r["json"])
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
    return {
        "version": 2,
        "query": {"stage": stage, "since": since},
        "project": {
            "entries": len(ents), "events": len(ev_rows),
            "stages": len(stage_entries),
            "first": min(firsts) if firsts else "",
            "last": max(days) if days else "",
            "active_days": len(days), "sessions": len(sessions),
        },
        "releases": releases,
        "since_release": since_release,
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


def _short(b: dict[str, Any]) -> list[str]:
    """What the stage was for, what was made and the best decision (its title cut
    at a word end, 110 characters or more)."""
    out: list[str] = _goal_line(b)
    if b["entries"]:
        m: dict[str, int] = b["made"]
        rel: str = f"; released {', '.join(b['releases'])}" if b["releases"] else ""
        out.append(f"  made: tasks {m['done']} done, {m['dropped']} dropped, "
                   f"{m['open']} open{rel}")
    if b["decided"]:
        d: dict[str, Any] = b["decided"][0]
        more: str = (
            f" (+{b['decided_total'] - 1} decisions)" if b["decided_total"] > 1 else ""
        )
        out.append(f"  decided: {d['id']} {d['owner'] or '-'}: {_cut(d['title'])}"
                   f"{_tag(d)}{more}")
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


def render_text(story: dict[str, Any], full: bool = False) -> str:
    """The story as text, stages in ledger order (oldest first). Open stages and
    the newest closed one in full, the next six in two lines, older ones as their
    first line; `full` (or a `--stage` query) prints every block in full, with
    every release."""
    stages: list[dict[str, Any]] = story["stages"]
    one: bool = bool(story["query"]["stage"])
    everything: bool = full
    full = full or one
    closed: list[str] = [b["id"] for b in stages if not b["open"] and b["entries"]]
    newest: list[str] = closed[::-1]  # newest first
    level: dict[str, int] = {}
    for k, sid in enumerate(newest):
        level[sid] = 2 if k < TEXT_FULL_CLOSED else 1 if k < (
            TEXT_FULL_CLOSED + TEXT_SHORT_CLOSED) else 0
    out: list[str] = []
    p: dict[str, Any] = story["project"]
    if not one:
        out.append(
            f"story: {p['stages']} stages, {p['entries']} entries, "
            f"{p['first'] or '?'} .. {p['last'] or '?'}, {p['active_days']} active "
            f"days, {p['sessions']} sessions"
        )
        out.append(_releases_line(story, everything))
        out += _now_text(story["now"])
        out.append("")
    for b in stages:
        out.append(first_line(b))
        lv: int = 2 if (full or b["open"]) else level.get(b["id"], 0)
        if lv == 2:
            out += _detail(b)
        elif lv == 1:
            out += _short(b)
        elif b["reason"] and b["status"] in ("dropped", "shelved"):
            out.append(f"  ended: {b['reason']}")  # why it never ran
    u: dict[str, Any] = story["unstaged"]
    if u["entries"] and not one:
        kinds: str = ", ".join(f"{n} {k}" for k, n in u["by_type"].items())
        out.append(f"no stage: {u['entries']} entries: {kinds} (rk list --all)")
        out += [f"  {x['id']} {x['status']} {x['title']}" for x in u["items"]]
    if not one:
        out.append("")
        out.append(
            "read an entry: rk show <ID>; one stage in full: rk story --stage S-n; "
            "as a page: rk story --format html, or /story in rk ui"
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
a.tr{font-size:11px;color:var(--mute);text-decoration:none;border-bottom:1px dotted}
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


def _id(eid: str, links: bool) -> str:
    """An entry id a human can find: a link into the viewer, or plain code."""
    t: str = _e(eid)
    if links:
        return f'<a class="id" href="/#/{t}" title="rk show {t}">{t}</a>'
    return f'<code class="id" title="rk show {t}">{t}</code>'


def _items(lst: list[dict[str, Any]], links: bool, show: str = "") -> str:
    out: list[str] = []
    for x in lst:
        tags: str = " ".join(
            '<span class="pin">pin</span>' if t == "pin"
            else f'<span class="tag">{_e(t)}</span>'
            for t in _tags(x)
        )
        # a served page can ask for the lineage (/trace, readable); a saved file
        # has no server
        trace: str = (
            f' <a class="tr" href="/trace?id={_e(x["id"])}" '
            f'title="what led to {_e(x["id"])} and what came of it">trace</a>'
            if links else ""
        )
        out.append(
            f"<li>{_id(x['id'], links)} <span class=\"mute\">{_e(x['owner'] or '-')}"
            f"</span> {_e(x['title'])}"
            f"{' ' + tags if tags else ''}{trace}"
            f"{' <b>needs you</b>' if show == 'wait' and x['owner'] == 'user' else ''}"
            "</li>"
        )
    return "<ul>" + "".join(out) + "</ul>" if out else ""


def _more(shown: int, total: int, cmd: str) -> str:
    if total <= shown:
        return ""
    return (f'<p class="tag">+{total - shown} more: '
            f"<code>{_e(cmd)}</code></p>")


def _head(b: dict[str, Any], links: bool) -> str:
    """The first line of a stage, as markup (id, title, window, status, counts)."""
    win: str = (
        f"{_e(b['from'])} .. {_e(b['to'])}" if b["from"] else "no dates"
    )
    kinds: str = ", ".join(f"{n} {_e(p)}" for p, n in b["by_type"].items())
    claim: str = f", claimed {_e(b['claim8'])}" if b["open"] and b["claim8"] else ""
    rels: str = "".join(
        f' <span class="rel">release {_e(r)}</span>' for r in b["releases"])
    return (
        f"{_id(b['id'], links)} <b>{_e(b['title'])}</b> "
        f"<span class=\"mute\">({win}, <span class=\"st-{_e(b['status'])}\">"
        f"{_e(b['status'])}</span>{claim})</span>{rels}"
        + (f" <span class=\"tag\">{b['entries']} entries: {kinds}</span>"
           if b["entries"] else "")
        + _goal_html(b, links)
    )


def _goal_html(b: dict[str, Any], links: bool) -> str:
    """Under the stage's head (also when it is folded): `goal` = its own
    description, `spec` = its spec approval with the id; nothing for neither."""
    out: str = ""
    if b["goal"]:
        out += f'<br><span class="goal">goal: {_e(b["goal"])}</span>'
    if b["spec"]:
        out += (f'<br><span class="goal">spec: {_e(b["spec"]["title"])} '
                f'({_id(b["spec"]["id"], links)})</span>')
    return out


def _body(b: dict[str, Any], links: bool) -> str:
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
        rows.append(("decided", _items(b["decided"], links) + _more(
            len(b["decided"]), b["decided_total"],
            f"rk list --stage {sid} --type decision --all")))
    if b["replaced"]:
        rows.append(("replaced", "<ul>" + "".join(
            f"<li>{_id(r['old'], links)} &rarr; {_id(r['new'], links)}</li>"
            for r in b["replaced"]) + "</ul>" + _more(
                len(b["replaced"]), b["replaced_total"], f"rk show {sid}")))
    if b["left_open"]:
        rows.append(("left open", _items(b["left_open"], links, "wait") + _more(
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


def _releases_html(story: dict[str, Any], links: bool) -> str:
    """The Releases strip: one card per release, newest first, with its date, its
    entry and the stage it belongs to; and what happened since the newest."""
    rel: list[dict[str, Any]] = story["releases"]
    if not rel:
        return ('<section id="releases"><h2>Releases</h2><p class="mute">No release '
                "marked. Mark one with <code>rk set &lt;ID&gt; --milestone "
                "&lt;name&gt;</code>.</p></section>")
    cards: str = "".join(
        '<div class="card"><span class="rel">' + _e(r["name"]) + "</span> "
        f"{_e(r['date'])} {_id(r['id'], links)}"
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


def _now_html(now: dict[str, Any], links: bool) -> str:
    out: list[str] = ['<section id="now"><h2>Now</h2>']
    for s in now["stages"]:
        who: str = (
            f"claimed by <code>{_e(s['claim8'])}</code>"
            + (f" since {_e(s['since'])}" if s["since"] else "")
            if s["claim"] else "not claimed by a session"
        )
        out.append(
            f'<div class="card live" id="stage-{_e(s["id"])}">'
            f"{_id(s['id'], links)} <b>{_e(s['title'])}</b> "
            f'<span class="mute">{who}</span>{_goal_html(s, links)}'
        )
        if s["running"]:
            out.append("<h3>Running</h3>" + _items(s["running"], links) + _more(
                len(s["running"]), s["running_total"],
                f"rk list --stage {s['id']} --status running"))
        else:
            out.append('<p class="mute">nothing running</p>')
        if s["needs_you"]:
            out.append('<h3>Waiting for you</h3>' + _items(
                s["needs_you"], links) + _more(
                    len(s["needs_you"]), s["needs_you_total"],
                    f"rk list --stage {s['id']} --owner user"))
        if s["decided"]:
            out.append("<h3>Decided (pinned first)</h3>" + _items(
                s["decided"], links) + _more(
                    len(s["decided"]), s["decided_total"],
                    f"rk list --stage {s['id']} --type decision --all"))
        out.append("</div>")
    if now["other_running"]:
        out.append('<div class="card live"><h3>Running outside an open stage</h3>'
                   + _items(now["other_running"], links) + "</div>")
    if not now["stages"] and not now["other_running"]:
        out.append('<p class="mute">no stage is open</p>')
    if now["planned"]:
        out.append('<div class="card"><h3>Planned</h3><ul>' + "".join(
            f"<li>{_id(x['id'], links)} {_e(x['title'])}</li>"
            for x in now["planned"]) + "</ul></div>")
    out.append("</section>")
    return "".join(out)


def _month(b: dict[str, Any]) -> str:
    return (b["to"] or b["from"] or b["last"])[:7] or "undated"


def render_html(story: dict[str, Any], app_links: bool = True) -> str:
    """One self-contained page: summary, releases, time strip, the now block, then
    the closed stages newest first by month; older stages fold, the oldest months
    to one line. `app_links`: ids link to the viewer (`/#/<ID>`); without them
    (a saved file) an id is text with `rk show <ID>` as its hint."""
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
        "" if app_links else (
            '<p class="mute">A saved copy, its ids are plain text: open it through '
            "<code>rk ui</code> and /story to get clickable ids.</p>"),
        f'<p class="mute">{p["stages"]} stages, {p["entries"]} entries, '
        f'{_e(p["first"] or "?")} .. {_e(p["last"] or "?")}, {p["active_days"]} '
        f'active days, {p["sessions"]} sessions. Find any entry with '
        "<code>rk show &lt;ID&gt;</code>"
        + (" or click its id." if app_links else ".") + "</p>",
        _releases_html(story, app_links),
        _strip(stages, p["last"]),
        _now_html(story["now"], app_links),
        '<section id="past"><h2>Past stages, newest first</h2>',
    ]
    shown: int = 0
    if not past:
        parts.append('<p class="mute">no closed stage yet</p>')
    for k, mo in enumerate(months):
        group: list[dict[str, Any]] = by_month[mo]
        if k >= HTML_MONTHS:  # one line per old month
            ids: str = ", ".join(_id(b["id"], app_links) for b in group)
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
                f"<summary>{_head(b, app_links)}</summary>"
                f"{_body(b, app_links)}</details>"
            )
    u: dict[str, Any] = story["unstaged"]
    if u["entries"]:
        kinds: str = ", ".join(f"{n} {_e(k)}" for k, n in u["by_type"].items())
        parts.append(f'<p class="mute">No stage: {u["entries"]} entries '
                     f"({kinds}). <code>rk list --all</code></p>"
                     + _items(u["items"], app_links))
    parts.append("</section></main></body></html>\n")
    return "".join(parts)


# ---- trace -----------------------------------------------------------------

HUB: int = 12  # a node linked from or to more entries is listed, not walked through
TRACE_NODES: int = 30
TRACE_LINES: int = 40
TRACE_PER_PARENT: int = 3  # nodes shown under one parent from the second step on
ID_RE: re.Pattern[str] = re.compile(r"^[A-Z]{1,3}-[1-9][0-9]*$")
# up: why an entry exists; down: what came of it. Label by the neighbour's type.
UP_LABELS: dict[str, str] = {
    "deferred": "BECAUSE OF", "debt": "BECAUSE OF", "decision": "RULED BY",
    "task": "FOLLOWS",
}
DOWN_LABELS: dict[str, str] = {
    "task": "BUILT BY", "debt": "RAISED", "deferred": "RAISED",
    "decision": "DECIDED AFTER",
}
DOWN_ORDER: tuple[str, ...] = ("BUILT BY", "THEN", "RAISED", "DECIDED AFTER")


def _label(side: str, parent: dict[str, Any], n: dict[str, Any]) -> str:
    if side == "up":
        return UP_LABELS.get(n["type"], "EARLIER")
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
    con: sqlite3.Connection, root: str, depth: int = 2, side: str = "both"
) -> dict[str, Any]:
    """The lineage of an entry (`root` an id) or of a file (`root` a repo path).

    Entry: `up` = what it links to and came from, `down` = what links to it, each
    side walked `depth` steps in time order (a neighbour created before a node is
    upstream of it, after is downstream); the supersede chain inline; stages are
    never walked. Path: the entries that name the file (changed it, renamed it or
    cite it), newest first, each with the decisions and events behind it. Caps:
    TRACE_NODES nodes in all; a node with more than HUB links is listed but not
    walked through (`cut`). Raises KeyError for an id that is not in the ledger."""
    ents, nbr = _graph(con)
    if ID_RE.match(root):
        if root not in ents:
            raise KeyError(root)
        return _trace_entry(con, ents, nbr, root, depth, side)
    return _trace_path(con, ents, nbr, root)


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
                        cut.append({"id": n, "why": "node cap"})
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
    chain: list[str] = _chain(ents, root)
    return {
        "root": root, "kind": "entry",
        "head": {
            **_brief(r), "pin": r["pin"], "created": _day(r["created"]),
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
    norm: str = re.sub(r"^(\./)+", "", path.replace("\\", "/"))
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
            f"{_clip(n['title'], 70)}{pin}{tail}")


def _count(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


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
            out.append(f"{' ' * indent}{k['label']}: {_tline(k)}")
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
    else:
        st: dict[str, str] = h["stage"]
        stage: str = ""
        if st["id"]:
            stage = f" in {st['id']}" + (
                f" (closed {st['closed']})" if st["closed"] else f" ({st['status']})")
        out.append(f"{tr['root']} {h['type']} {h['status']} ({h['owner'] or '-'})"
                   f"{stage}, created {h['created']}" + (" [pin]" if h["pin"] else ""))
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
            present: list[str] = list(dict.fromkeys(n["label"] for n in mine))
            order: list[str] = (
                present if sd == "up"
                else [x for x in DOWN_ORDER if x in present]
                + [x for x in present if x not in DOWN_ORDER]
            )
            for lab in order:
                out.append(f"  {lab}")
                for n in (x for x in mine if x["label"] == lab):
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


def render_trace_html(tr: dict[str, Any]) -> str:
    """The page behind a /story `trace` link: render_trace's text in one <pre>,
    escaped, each entry id a link into the viewer. No script, no external file."""

    def link(m: re.Match[str]) -> str:
        return f'<a class="id" href="/#/{m[0]}">{m[0]}</a>'

    text: str = re.sub(
        r"\b[A-Z]{1,3}-[1-9][0-9]*\b", link, _e(render_trace(tr))
    )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Trace {_e(tr['root'])}</title><style>{CSS}"
        "pre{font:13px/1.5 ui-monospace,monospace;white-space:pre-wrap}"
        "</style></head><body><main><h1>Trace "
        f"{_e(tr['root'])}</h1>"
        '<p class="mute"><a class="id" href="/story">project story</a> &middot; '
        "the same as <code>rk trace</code></p>"
        f"<pre>{text}</pre></main></body></html>\n"
    )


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
        description="What led to an entry and what came of it, or which entries "
        "touched a file. Reads the ledger's index; writes nothing.",
    )
    p.add_argument("root", metavar="ID|PATH", help="an entry id or a repo path")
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
                con, a.root, a.depth, "up" if a.up else "down" if a.down else "both")
        finally:
            con.close()
    except ledger.LedgerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyError:
        print(f"error: no entry {a.root}", file=sys.stderr)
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
                   help="one stage, in full")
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
            data: dict[str, Any] = build(con, a.stage, a.since)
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
        sys.stdout.write(render_html(data, app_links=False))
    else:
        sys.stdout.write(render_text(data, full=a.full))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
